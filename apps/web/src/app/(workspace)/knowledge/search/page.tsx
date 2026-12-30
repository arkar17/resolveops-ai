import type { Metadata } from "next";
import Link from "next/link";

import { SearchForm } from "@/components/search-form";
import {
  getMe,
  getSearchMethods,
  type SearchMethod,
  searchPolicies,
  type SearchProblem,
  type SearchResults,
} from "@/lib/api";
import { formatDay, formatEffectiveDates, METHOD_LABELS } from "@/lib/format";

export const metadata: Metadata = { title: "Search policies" };

const ABOUT: Record<SearchMethod, string> = {
  "full-text": "It finds passages with at least half of your words.",
  bm25: "It finds passages with any of your words.",
  semantic: "It shows the closest passages, even when no policy answers the question.",
  hybrid: "It shows the closest passages, even when no policy answers the question.",
};

const PROBLEMS: Record<SearchProblem, string> = {
  invalid: "Check the search words and the date. Searches can be up to 300 characters.",
  updating: "A policy has just changed, and the search index is being updated. Try again soon.",
  unavailable: "This search method is not available now. This does not mean that nothing was found.",
};

export default async function SearchPage({ searchParams }: PageProps<"/knowledge/search">) {
  const params = await searchParams;
  const query = typeof params.q === "string" ? params.q.trim() : "";
  const date = typeof params.date === "string" && params.date ? params.date : undefined;
  const [me, available] = await Promise.all([getMe(), getSearchMethods()]);
  const method = available.methods.find((item) => item === params.method) ?? available.default;
  const results = query ? await searchPolicies(query, date, method) : undefined;
  const fullText = new URLSearchParams({ q: query, method: "full-text", ...(date && { date }) });
  return (
    <>
      <p>
        <Link href="/knowledge">Back to knowledge</Link>
      </p>
      <h1>Search results</h1>
      <SearchForm key={`${query} ${date} ${method}`} query={query} date={date} method={method} />
      {results === undefined && <p className="empty">Enter words to search for.</p>}
      {typeof results === "string" && (
        <div role="alert" className="empty">
          <p>{PROBLEMS[results]}</p>
          {results !== "invalid" && method !== "full-text" && (
            <p>
              <Link href={`/knowledge/search?${fullText}`}>Use full-text search instead</Link>
            </p>
          )}
        </div>
      )}
      {typeof results === "object" && (
        <Results results={results} timezone={me.organization.timezone} />
      )}
    </>
  );
}

function Results({ results, timezone }: { results: SearchResults; timezone: string }) {
  const { items, method } = results;
  if (items.length === 0) {
    return (
      <>
        <p className="muted">
          No results from policies in force on {formatDay(results.as_of, timezone)}.{" "}
          {METHOD_LABELS[method]} search was used.
        </p>
        <p className="empty">{whyEmpty(results)}</p>
      </>
    );
  }
  return (
    <>
      <p className="muted">
        {items.length} {items.length === 1 ? "passage" : "passages"} from policies in force on{" "}
        {formatDay(results.as_of, timezone)}. {METHOD_LABELS[method]} search was used. {ABOUT[method]}
      </p>
      <ol className="results">
        {items.map((item) => (
          <li key={item.passage_id}>
            <h2>
              <Link
                href={`/knowledge/${item.policy_id}/versions/${item.version}?passage=${item.section}`}
              >
                {item.heading ?? item.title}
              </Link>
            </h2>
            <p className="muted small">
              {item.title}, version {item.version} · {formatEffectiveDates(item, timezone)} ·{" "}
              <span className="identifier">{item.passage_id}</span>
            </p>
            <p className="snippet">
              {item.snippet.map((part, index) =>
                part.match ? <mark key={index}>{part.text}</mark> : part.text,
              )}
            </p>
          </li>
        ))}
      </ol>
    </>
  );
}

function whyEmpty({ method, terms }: SearchResults): string {
  if (method === "semantic" || method === "hybrid") {
    return "No policy that you can read was in force on this date.";
  }
  if (terms.length === 0) {
    return "These words are too common to search for. Add a more specific word.";
  }
  return method === "bm25"
    ? "No policy passage contains any of these words."
    : "No policy passage contains enough of these words. Try fewer or different words.";
}
