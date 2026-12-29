/**
 * Cloudflare Email Worker for Myntos inbound email invoice intake (@myntos.no).
 *
 * Bound to the Cloudflare Email Routing catch-all rule on myntos.no. Specific
 * routing rules (kontakt@myntos.no, conduct@myntos.no, etc.) take precedence
 * over catch-all automatically in Cloudflare Email Routing.
 *
 * Signs the raw RFC 5322 message with HMAC-SHA256 using INBOUND_EMAIL_WEBHOOK_SECRET
 * and forwards it to Myntos backend's POST /api/v1/webhooks/inbound-email.
 */

export interface Env {
  WEBHOOK_URL: string;
  INBOUND_EMAIL_WEBHOOK_SECRET: string;
}

interface ForwardableEmailMessage {
  readonly from: string;
  readonly to: string;
  readonly headers: Headers;
  readonly raw: ReadableStream<Uint8Array>;
  readonly rawSize: number;
  setReject(reason: string): void;
}

const MAX_RAW_BYTES = 25 * 1024 * 1024;
const MAX_ENVELOPE_HEADER_CHARS = 512;

function isAllowedWebhookUrl(rawUrl: string): boolean {
  try {
    const parsed = new URL(rawUrl);
    return parsed.protocol === "https:" && parsed.username === "" && parsed.password === "";
  } catch {
    return false;
  }
}

function toHex(buffer: ArrayBuffer): string {
  const bytes = new Uint8Array(buffer);
  let out = "";
  for (let i = 0; i < bytes.length; i++) {
    out += bytes[i].toString(16).padStart(2, "0");
  }
  return out;
}

async function readRawWithPrefix(
  stream: ReadableStream<Uint8Array>,
  prefix: Uint8Array,
  maxRawBytes: number,
): Promise<{ combined: Uint8Array<ArrayBuffer>; rawView: Uint8Array<ArrayBuffer> } | null> {
  const reader = stream.getReader();
  const chunks: Uint8Array[] = [];
  let totalRaw = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      if (!value || value.byteLength === 0) continue;
      totalRaw += value.byteLength;
      if (totalRaw > maxRawBytes) {
        await reader.cancel();
        return null;
      }
      chunks.push(value);
    }
  } finally {
    reader.releaseLock();
  }

  // Allocate a single contiguous buffer holding [signingPrefix || rawEmail] so
  // signing and forwarding share memory without a 2x 25 MiB copy in the Worker.
  const combined = new Uint8Array(prefix.byteLength + totalRaw);
  combined.set(prefix, 0);
  let offset = prefix.byteLength;
  for (const chunk of chunks) {
    combined.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return { combined, rawView: combined.subarray(prefix.byteLength) };
}

async function signCombined(secret: string, combined: Uint8Array<ArrayBuffer>): Promise<string> {
  const encoder = new TextEncoder();
  const key = await crypto.subtle.importKey(
    "raw",
    encoder.encode(secret),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"],
  );
  const sig = await crypto.subtle.sign("HMAC", key, combined);
  return `sha256=${toHex(sig)}`;
}

// Infrastructure / routing / transient status codes that must trigger a
// Cloudflare Email Routing retry instead of silently dropping an invoice.
const RETRYABLE_CLIENT_STATUSES = new Set([401, 403, 404, 405, 408, 429]);

export default {
  async email(message: ForwardableEmailMessage, env: Env): Promise<void> {
    // Trim once so trailing whitespace/newlines from `wrangler secret put`
    // match backend `.strip()` during HMAC verification instead of looping 401s.
    const webhookUrl = env.WEBHOOK_URL?.trim() ?? "";
    const webhookSecret = env.INBOUND_EMAIL_WEBHOOK_SECRET?.trim() ?? "";
    if (!webhookSecret || !webhookUrl) {
      // Throw so Cloudflare retries rather than silently dropping invoices on misconfiguration (SEC-41).
      throw new Error("myntos-inbound-email: missing WEBHOOK_URL or INBOUND_EMAIL_WEBHOOK_SECRET");
    }

    if (!isAllowedWebhookUrl(webhookUrl)) {
      // Never transmit raw customer invoices or HMAC signatures over cleartext HTTP.
      throw new Error("myntos-inbound-email: WEBHOOK_URL must use https://");
    }

    if (Number.isFinite(message.rawSize) && message.rawSize > MAX_RAW_BYTES) {
      message.setReject("Message exceeds the 25 MB limit for Myntos invoice intake.");
      return;
    }

    const timestamp = String(Math.floor(Date.now() / 1000));
    // Restrict envelope headers to printable ASCII and bounded length so Fetch
    // Headers never throws TypeError on non-ISO-8859-1 SMTPUTF8 addresses and
    // signing delimiters (\r/\n) or oversized values can never be smuggled.
    // Trim AFTER slicing so a space at byte 512 is never signed while Fetch
    // strips trailing HTTP OWS from the header value.
    const envelopeFrom = (message.from || "")
      .replace(/[^\x20-\x7e]/g, "")
      .trim()
      .slice(0, MAX_ENVELOPE_HEADER_CHARS)
      .trim();
    const envelopeTo = (message.to || "")
      .replace(/[^\x20-\x7e]/g, "")
      .trim()
      .slice(0, MAX_ENVELOPE_HEADER_CHARS)
      .trim();
    const prefix = new TextEncoder().encode(
      `${timestamp}\n${envelopeTo.toLowerCase()}\n${envelopeFrom.toLowerCase()}\n`,
    );

    const payload = await readRawWithPrefix(message.raw, prefix, MAX_RAW_BYTES);
    if (payload === null) {
      message.setReject("Message exceeds the 25 MB limit for Myntos invoice intake.");
      return;
    }

    const signature = await signCombined(webhookSecret, payload.combined);

    const response = await fetch(webhookUrl, {
      method: "POST",
      headers: {
        "Content-Type": "message/rfc822",
        "X-Myntos-Timestamp": timestamp,
        "X-Myntos-Signature": signature,
        "X-Myntos-Envelope-From": envelopeFrom,
        "X-Myntos-Envelope-To": envelopeTo,
      },
      body: payload.rawView,
      redirect: "error",
      signal: AbortSignal.timeout(25_000),
    });

    try {
      if (RETRYABLE_CLIENT_STATUSES.has(response.status) || response.status >= 500) {
        // Throw so Cloudflare retries transient failures, secret-rotation 401s,
        // and proxy/routing 403/404/405/408 glitches instead of dropping mail.
        throw new Error(`Myntos webhook returned ${response.status}`);
      }

      if (response.ok) {
        // Handle accepted, ignored, and policy-rejected deliveries uniformly at
        // SMTP level so bounces cannot be used as an oracle to enumerate active
        // company addresses, inbox switches, or strict allowlist policies.
        return;
      }

      // Permanent payload rejection (e.g. 400/413/422 malformed email): log
      // without bouncing spam or leaking internal details.
      console.error(`myntos-inbound-email: webhook rejected request with status ${response.status}`);
    } finally {
      await response.body?.cancel().catch(() => {});
    }
  },
};
