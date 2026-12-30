import Link from "next/link";

export const PAGE_SIZE = 25;

export function Pagination({ path, page, total }: { path: string; page: number; total: number }) {
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  if (pages === 1 && page === 1) return null;
  return (
    <nav aria-label="Pages" className="pagination">
      {page > 1 && <Link href={`${path}?page=${Math.min(page - 1, pages)}`}>Previous</Link>}
      <span>
        Page {page} of {pages}
      </span>
      {page < pages && <Link href={`${path}?page=${page + 1}`}>Next</Link>}
    </nav>
  );
}
