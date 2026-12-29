/**
 * Static command snippets, setup steps, and JSON-LD schema for /selvhosting/.
 * Extracted from selvhosting.astro for modularity.
 */

export const dockerCloneCmd = `git clone https://github.com/andreasviner/myntos.git
cd myntos`;

export const dockerInitCmd = `# Lager minimal .env med tilfeldig databasepassord og 6 Fernet-krypteringsnøkler
./scripts/init-selfhost.sh`;

export const dockerUpCmd = `docker compose up -d --build`;

export const dockerVerifyCmd = `# Sjekk at API-et svarer (features: {} betyr ren selvhostet kjerne uten KI-tillegg)
curl -s http://localhost:8080/api/v1/health`;

export const prodInitCmd = `# Direkte HTTPS med automatisk Let's Encrypt via Caddy (aktiverer docker-compose.https.yml)
./scripts/init-selfhost.sh https://regnskap.dittdomene.no
docker compose up -d --build`;

export const prodProxyInitCmd = `# Bak eksisterende Nginx, Traefik eller Caddy på vertsmaskinen (binder til 127.0.0.1:8080)
./scripts/init-selfhost.sh --behind-proxy https://regnskap.dittdomene.no
docker compose up -d --build`;

export const reverseProxyCaddy = `regnskap.dittdomene.no {
    reverse_proxy 127.0.0.1:8080
}`;

export const bareMetalBackend = `# 1. Generer .env (eller kopier .env.example) og opprett tabeller i PostgreSQL
./scripts/init-selfhost.sh https://regnskap.dittdomene.no

cd backend
uv sync --no-dev
uv run alembic upgrade head
uv run uvicorn myntos.main:app --host 127.0.0.1 --port 8000 --proxy-headers`;

export const bareMetalFrontend = `# 2. Bygg statisk nettapp (tom PUBLIC_API_BASE_URL bruker samme opphav via Caddy)
cd ../frontend
pnpm install --frozen-lockfile
PUBLIC_API_BASE_URL="" \\
  PUBLIC_SITE_URL="https://regnskap.dittdomene.no" \\
  PUBLIC_TIMELISTER_BASE_URL="" \\
  PUBLIC_ANSATT_BASE_URL="" \\
  PUBLIC_TRUSTPILOT_URL="" \\
  pnpm build`;

export const bareMetalCaddy = `regnskap.dittdomene.no {
    handle /api/v1/* {
        reverse_proxy 127.0.0.1:8000 {
            flush_interval -1
        }
    }

    @backendOAuth path /.well-known/oauth-protected-resource /.well-known/oauth-protected-resource/api/v1/mcp /.well-known/oauth-authorization-server /.well-known/oauth-authorization-server/api/v1/mcp /.well-known/openid-configuration /.well-known/openai-apps-challenge /authorize
    handle @backendOAuth {
        reverse_proxy 127.0.0.1:8000
    }

    handle {
        encode zstd gzip
        root * /sti/til/myntos/frontend/dist/client
        file_server
    }
}`;

export const mcpConfigSnippet = `{
  "mcpServers": {
    "myntos": {
      "url": "https://regnskap.dittdomene.no/api/v1/mcp"
    }
  }
}`;

export const driftKeyCmd = `docker compose exec backend python -m myntos.auth.operator`;

export const backupCmd = `# 1. Database (PostgreSQL, med pipefail slik at feil aldri lager tom fil)
set -o pipefail
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' \\
  | gzip > "myntos-db-$(date +%F).sql.gz"

# 2. Bilagsarkiv og krypteringsnøkler (ta vare på alle tre sammen, kun lesbar for deg)
(umask 077 && tar -czf "myntos-bilag-$(date +%F).tar.gz" \\
  data/bilag .env $([ -d secrets ] && echo secrets))`;

export const upgradeCmd = `git pull
docker compose up -d --build`;

export const quickSteps = [
  {
    name: 'Hent kildekoden',
    text: 'Klon det offentlige Myntos-repositoriet fra GitHub til serveren eller maskinen din.',
  },
  {
    name: 'Lag konfigurasjon og krypteringsnøkler',
    text: 'Kjør ./scripts/init-selfhost.sh for å generere .env med tilfeldig databasepassord og seks dedikerte Fernet-nøkler for 2FA, ID-porten, lønn, kryptert bilagslager, databasefelter og webhooks.',
  },
  {
    name: 'Start PostgreSQL, backend og nettapp',
    text: 'Kjør docker compose up -d --build. Databasen migreres automatisk og Myntos åpner på http://localhost:8080.',
  },
  {
    name: 'Opprett bruker og regnskap',
    text: 'Åpne nettleseren, lag din første konto og sett opp selskapet. E-postserver er valgfritt for å komme i gang.',
  },
];

export const selvhostingSchema = [
  {
    '@type': 'BreadcrumbList',
    itemListElement: [
      { '@type': 'ListItem', position: 1, name: 'Myntos', item: 'https://myntos.no/' },
      {
        '@type': 'ListItem',
        position: 2,
        name: 'Selvhosting av Myntos',
        item: 'https://myntos.no/selvhosting/',
      },
    ],
  },
  {
    '@type': 'HowTo',
    name: 'Slik selvhoster du Myntos med Docker Compose',
    description:
      'Steg-for-steg-guide for å kjøre hele regnskapskjernen i Myntos på din egen server med PostgreSQL, FastAPI og Caddy.',
    totalTime: 'PT5M',
    tool: [
      { '@type': 'HowToTool', name: 'Docker og Docker Compose v2' },
      { '@type': 'HowToTool', name: 'Git' },
    ],
    step: quickSteps.map((s, idx) => ({
      '@type': 'HowToStep',
      position: idx + 1,
      name: s.name,
      text: s.text,
    })),
  },
];
