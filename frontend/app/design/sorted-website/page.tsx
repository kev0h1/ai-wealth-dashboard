import type { Metadata } from "next";
import Link from "next/link";

export const metadata: Metadata = { robots: { index: false, follow: false } };

const directions = [
  {
    id: "a",
    title: "App first",
    text: "The download and full app screen sit side by side on desktop. The rest of the page follows each money decision in turn.",
  },
  {
    id: "b",
    title: "Payday story",
    text: "The download sits above a centred app preview. Upcoming payments and suggested moves are grouped together.",
  },
] as const;

export default async function Page({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const query = await searchParams;
  const mode = query.mode === "light" ? "light" : "dark";
  const variant = directions.find(item => item.id === query.variant)?.id ?? "a";

  return (
    <main className="min-h-dvh bg-slate-50 px-4 py-8 text-slate-900 dark:bg-slate-900 dark:text-slate-100 lg:px-8">
      <div className="mx-auto max-w-4xl">
        <h1 className="text-xl font-bold">Sorted marketing website</h1>
        <p className="mt-3 max-w-2xl text-sm leading-6 text-slate-600 dark:text-slate-300">
          Both directions use the latest marketing kit screenshots, with Google Play and the Terms and Privacy pages ready to open.
        </p>
        <nav aria-label="Preview theme" className="mt-5 flex flex-wrap gap-3">
          {["light", "dark"].map(theme => (
            <Link
              prefetch={false}
              key={theme}
              href={`?variant=${variant}&mode=${theme}`}
              className="inline-flex min-h-11 items-center rounded-xl border border-slate-300 px-4 text-sm font-medium hover:bg-slate-100 focus-visible:outline-2 focus-visible:outline-indigo-500 dark:border-slate-600 dark:hover:bg-slate-800"
              aria-current={theme === mode ? "true" : undefined}
            >
              {theme === "light" ? "Light theme" : "Dark theme"}
            </Link>
          ))}
        </nav>
        <div className="mt-6 grid gap-4 md:grid-cols-2">
          {directions.map(item => (
            <article
              key={item.id}
              className={`rounded-2xl border bg-white p-5 dark:bg-slate-800 ${item.id === variant ? "border-indigo-500" : "border-slate-200 dark:border-slate-700"}`}
            >
              <h2 className="text-base font-bold">{item.id.toUpperCase()} · {item.title}</h2>
              <p className="mt-3 text-sm leading-6 text-slate-600 dark:text-slate-300">{item.text}</p>
              <a
                href={`/design/sorted-website/${item.id}/${mode}.html`}
                className="mt-5 inline-flex min-h-11 items-center rounded-xl bg-indigo-600 px-4 text-sm font-semibold text-white hover:bg-indigo-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-500"
              >
                Open {item.title}
              </a>
            </article>
          ))}
        </div>
      </div>
    </main>
  );
}
