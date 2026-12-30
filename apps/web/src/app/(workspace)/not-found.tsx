import Link from "next/link";

export default function NotFound() {
  return (
    <>
      <h1>Not found</h1>
      <p>This item does not exist, or your organization does not have access to it.</p>
      <p>
        <Link href="/cases">Back to cases</Link>
      </p>
    </>
  );
}
