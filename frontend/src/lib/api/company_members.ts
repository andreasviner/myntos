/**
 * Company-scoped members and invitations API client.
 *
 * Members and invitations belong to one company, not to the account.
 * See docs/company-isolation.md.
 */
import { json, request } from './core';

export interface Member {
  user_id: number;
  email: string;
  full_name: string;
  role: string;
  /** Capability strings granted by the member's role in this company (never branch on `role` names). */
  permissions?: string[];
  is_self: boolean;
  /**
   * Whether this colleague has proved through ID-porten who they are.
   *
   * The fact travels; the fødselsnummer behind it never leaves the server.
   */
  government_linked: boolean;
  /** The name ID-porten gave, when there is one. */
  government_name: string | null;
  /** ISO 8601, when the link was last renewed by a login. */
  government_verified_at: string | null;
}

export interface Invitation {
  id: number;
  email: string;
  role: string;
  expires_at: string;
  /** Who it was addressed to, when the inviter named somebody. */
  full_name: string | null;
  /** ISO 8601. Null only on responses that predate the field. */
  created_at: string | null;
  /** The colleague who sent it. Null once that account is gone. */
  invited_by: string | null;
  /** Only ever populated on the response that created it, since the token is stored hashed. */
  invite_url: string | null;
  /**
   * Whether the mail service took the invitation.
   *
   * False covers both a deployment with no mail configured and a message the
   * relay refused; either way the invitation exists and the link is the way
   * round it. True is not "arrived": Cloudflare answers before its spam filter
   * runs, which is why the pages show the link whatever this says. Null on the
   * listing, which is not about a fresh invitation and where nobody is waiting
   * to hear.
   */
  email_sent: boolean | null;
}

export const listMembers = (companyId: number): Promise<Member[]> =>
  request<Member[]>(`/api/v1/companies/${companyId}/members`);

export const listInvitations = (companyId: number): Promise<Invitation[]> =>
  request<Invitation[]>(`/api/v1/companies/${companyId}/invitations`);

/**
 * Invite an address to one company's books, optionally naming the person.
 *
 * The name is a label and never a check: acceptance still requires signing in
 * as the invited address. What it buys is an email that greets somebody and a
 * register role list that can show a board member has been asked.
 */
export const inviteMember = (
  companyId: number,
  email: string,
  role: string,
  fullName?: string | null,
  options?: { employeeId?: number | null; portal?: 'regnskap' | 'timelister' | 'ansatt' | null },
): Promise<Invitation> =>
  json<Invitation>(`/api/v1/companies/${companyId}/invitations`, 'POST', {
    email,
    role,
    full_name: fullName ?? null,
    ...(options?.employeeId !== undefined ? { employee_id: options.employeeId } : {}),
    ...(options?.portal !== undefined && options.portal !== null ? { portal: options.portal } : {}),
  });

/**
 * Send a pending invitation again, with a new link.
 *
 * The previous link stops working, because only the token's hash is stored and
 * there is no way to send the old one twice. The message says so. The row keeps
 * its id, its role and its name, which is the difference from revoking and
 * retyping the address.
 */
export const resendInvitation = (companyId: number, invitationId: number): Promise<Invitation> =>
  json<Invitation>(
    `/api/v1/companies/${companyId}/invitations/${invitationId}/send-again`,
    'POST',
    {},
  );

export const revokeInvitation = (companyId: number, invitationId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/invitations/${invitationId}`, {
    method: 'DELETE',
  });

export const changeMemberRole = (
  companyId: number,
  userId: number,
  role: string,
): Promise<Member> =>
  json<Member>(`/api/v1/companies/${companyId}/members/${userId}`, 'PATCH', { role });

/** Take away someone's access to these books, or give up your own. */
export const removeMember = (companyId: number, userId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/members/${userId}`, {
    method: 'DELETE',
  });
