import Link from "next/link";

export default function NotFound() {
  return (
    <main className="standalone">
      <h1>Page not found</h1>
      <p>
        <Link href="/cases">Go to cases</Link>
      </p>
    </main>
  );
}
