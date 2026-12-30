import type { Metadata } from "next";
import Link from "next/link";

import { PAGE_SIZE, Pagination } from "@/components/pagination";
import { getAnswerOptions, getMe, getMyAnswers, getSearchMethods } from "@/lib/api";
import { formatTime, OUTCOME_LABELS, pageNumber } from "@/lib/format";

import { AskForm } from "./ask-form";

export const metadata: Metadata = { title: "Ask a policy question" };

export default async function AskPage({ searchParams }: PageProps<"/ask">) {
  const page = pageNumber((await searchParams).page);
  const [me, options, search, answers] = await Promise.all([
    getMe(),
    getAnswerOptions(),
    getSearchMethods(),
    getMyAnswers(PAGE_SIZE, (page - 1) * PAGE_SIZE),
  ]);
  return (
    <>
      <h1>Ask a policy question</h1>
      {options.provider === "none" && (
        <p className="notice notice-warning">
          No AI model is connected yet, so questions cannot be answered. You will still see the policy
          passages that were found.
        </p>
      )}
      {options.provider === "demo" && (
        <p className="notice notice-warning">
          Demo mode. Answers are scripted examples, not written by an AI model. Only the demo questions
          below work.
        </p>
      )}
      <AskForm
        methods={search.methods}
        defaultMethod={search.default}
        demoQuestions={options.demo_questions}
      />
      <section>
        <h2>Your questions</h2>
        <p className="muted small">
          Only you can see them. They are deleted after {options.retention_days} days.
        </p>
        {answers.items.length === 0 ? (
          <p className="empty">You have not asked anything yet.</p>
        ) : (
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th scope="col">Question</th>
                  <th scope="col">Result</th>
                  <th scope="col">Asked</th>
                </tr>
              </thead>
              <tbody>
                {answers.items.map((item) => (
                  <tr key={item.answer_id}>
                    <td className="question">
                      <Link href={`/ask/${item.answer_id}`}>{item.question}</Link>
                    </td>
                    <td>
                      {OUTCOME_LABELS[item.outcome]}
                      {item.is_demo && <span className="muted"> (demo)</span>}
                    </td>
                    <td className="nowrap">{formatTime(item.asked_at, me.organization.timezone)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <Pagination path="/ask" page={page} total={answers.total} />
      </section>
    </>
  );
}
