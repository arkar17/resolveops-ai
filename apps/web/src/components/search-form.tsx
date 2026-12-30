import Form from "next/form";

import { getSearchMethods, type SearchMethod } from "@/lib/api";
import { METHOD_LABELS } from "@/lib/format";

export async function SearchForm({
  query,
  date,
  method,
}: {
  query?: string;
  date?: string;
  method?: SearchMethod;
}) {
  const available = await getSearchMethods();
  return (
    <Form action="/knowledge/search" className="search-form" role="search">
      <div>
        <label htmlFor="q">Search policies</label>
        <input id="q" name="q" type="search" required maxLength={300} defaultValue={query} />
      </div>
      <div>
        <label htmlFor="method">Search method</label>
        <select id="method" name="method" defaultValue={method ?? available.default}>
          {available.methods.map((item) => (
            <option key={item} value={item}>
              {METHOD_LABELS[item]}
            </option>
          ))}
        </select>
      </div>
      <div>
        <label htmlFor="date">In force on (optional)</label>
        <input id="date" name="date" type="date" defaultValue={date} />
      </div>
      <button type="submit" className="button">
        Search
      </button>
    </Form>
  );
}
