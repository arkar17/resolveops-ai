import "server-only";

import { cookies } from "next/headers";
import { notFound, redirect } from "next/navigation";
import { cache } from "react";
import createClient from "openapi-fetch";

import type { components, paths } from "./api-types";

type Schemas = components["schemas"];
export type Me = Schemas["MeOut"];
export type Case = Schemas["CaseOut"];
export type AuditEvent = Schemas["AuditEventOut"];
export type PolicyDocument = Schemas["DocumentOut"];
export type VersionSummary = Schemas["VersionSummaryOut"];
export type VersionDetail = Schemas["VersionDetailOut"];
export type SearchMethod = Schemas["SearchMethod"];
export type SearchResults = Schemas["SearchOut"];
export type Answer = Schemas["AnswerOut"];
export type AnswerSummary = Schemas["AnswerSummaryOut"];
export type Investigation = Schemas["InvestigationOut"];
export type Proposal = Schemas["ProposalOut"];
export type Ticket = Schemas["TicketOut"];
export type DevAccount = Schemas["DevAccountOut"];

/** Calls the API from the server, passing on only the browser's session cookie. */
async function api() {
  const session = (await cookies()).get("resolveops_session");
  return createClient<paths>({
    baseUrl: process.env.API_INTERNAL_URL ?? "http://127.0.0.1:8000",
    cache: "no-store",
    signal: AbortSignal.timeout(10_000),
    headers: session ? { Cookie: `${session.name}=${session.value}` } : {},
  });
}

/** Turns an API answer into data, a redirect, a not-found page or the error page. */
function unwrap<T>({ data, response }: { data?: T; response: Response }): T {
  if (response.status === 401) redirect("/sign-in");
  if (response.status === 404) notFound();
  if (data === undefined) throw new Error(`The API answered with status ${response.status}.`);
  return data;
}

export const getMe = cache(async (): Promise<Me> => unwrap(await (await api()).GET("/api/me")));

export async function getCases(limit: number, offset: number) {
  return unwrap(await (await api()).GET("/api/cases", { params: { query: { limit, offset } } }));
}

export async function getCase(caseId: string) {
  const path = { case_id: caseId };
  return unwrap(await (await api()).GET("/api/cases/{case_id}", { params: { path } }));
}

export async function getCaseEvents(caseId: string) {
  const params = { path: { case_id: caseId }, query: { limit: 100 } };
  return unwrap(await (await api()).GET("/api/cases/{case_id}/audit-events", { params }));
}

/** Null if the case was never investigated. */
export async function getLatestInvestigation(caseId: string): Promise<Investigation | null> {
  const params = { path: { case_id: caseId } };
  return unwrap(
    await (await api()).GET("/api/cases/{case_id}/investigations/latest", { params }),
  );
}

export async function getCaseProposals(caseId: string) {
  const params = { path: { case_id: caseId } };
  return unwrap(await (await api()).GET("/api/cases/{case_id}/proposals", { params }));
}

export async function getCaseClosures(caseId: string) {
  const params = { path: { case_id: caseId } };
  return unwrap(await (await api()).GET("/api/cases/{case_id}/closures", { params }));
}

export async function getCaseTickets(caseId: string) {
  const params = { path: { case_id: caseId } };
  return unwrap(await (await api()).GET("/api/cases/{case_id}/tickets", { params }));
}

export async function getProposals(limit: number, offset: number) {
  const params = { query: { limit, offset } };
  return unwrap(await (await api()).GET("/api/proposals", { params }));
}

export async function getProposal(proposalId: string) {
  const params = { path: { proposal_id: proposalId } };
  return unwrap(await (await api()).GET("/api/proposals/{proposal_id}", { params }));
}

export async function getOrganizationEvents(limit: number, offset: number) {
  const params = { query: { limit, offset } };
  return unwrap(await (await api()).GET("/api/audit-events", { params }));
}

export async function getDocuments(limit: number, offset: number) {
  const params = { query: { limit, offset } };
  return unwrap(await (await api()).GET("/api/documents", { params }));
}

export async function getDocument(policyId: string) {
  const params = { path: { policy_id: policyId } };
  return unwrap(await (await api()).GET("/api/documents/{policy_id}", { params }));
}

export async function getDocumentVersion(policyId: string, version: number) {
  const params = { path: { policy_id: policyId, version } };
  return unwrap(
    await (await api()).GET("/api/documents/{policy_id}/versions/{version}", { params }),
  );
}

export async function getSearchMethods() {
  return unwrap(await (await api()).GET("/api/search/methods"));
}

export type SearchProblem = "invalid" | "updating" | "unavailable";

/** The results, or why there are none. The API never switches to another method by itself. */
export async function searchPolicies(
  q: string,
  asOfDate: string | undefined,
  method: SearchMethod,
): Promise<SearchResults | SearchProblem> {
  const params = { query: { q, as_of_date: asOfDate, method } };
  const result = await (await api()).GET("/api/search", { params });
  if (result.response.status === 422) return "invalid"; // For example, 31 February.
  if (result.response.status === 503) {
    const code = result.error && "error" in result.error ? result.error.error.code : "";
    return code === "search_index_updating" ? "updating" : "unavailable";
  }
  return unwrap(result);
}

export async function getExplanationOptions() {
  return unwrap(await (await api()).GET("/api/explanations/options"));
}

export async function getAnswerOptions() {
  return unwrap(await (await api()).GET("/api/answers/options"));
}

export async function getMyAnswers(limit: number, offset: number) {
  const params = { query: { limit, offset } };
  return unwrap(await (await api()).GET("/api/answers", { params }));
}

export async function getAnswer(answerId: string) {
  const params = { path: { answer_id: answerId } };
  return unwrap(await (await api()).GET("/api/answers/{answer_id}", { params }));
}

/** Null when development sign-in is switched off. */
export async function getDevAccounts(): Promise<DevAccount[] | null> {
  const result = await (await api()).GET("/api/dev-auth/accounts");
  return result.response.status === 404 ? null : unwrap(result);
}
