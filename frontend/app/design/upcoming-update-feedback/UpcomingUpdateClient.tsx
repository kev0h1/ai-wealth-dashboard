"use client";

import { useEffect, useReducer, useRef, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { SheetFrame } from "@/components/SheetFrame";
import { DateField } from "@/components/DatePicker";
import MoneyText from "@/components/MoneyText";
import { applyChanges, EXAMPLES, figures, initialState, pending, reduce, shownRows, START_VERSION, updating, type Change, type Example, type Row, type Snapshot } from "./model";
import styles from "./preview.module.css";

const money = (value: number, hidden: boolean) => hidden ? `${value < 0 ? "−" : ""}£•••` : new Intl.NumberFormat("en-GB", { style: "currency", currency: "GBP" }).format(value).replace("-", "−");
const day = (value: string) => new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", timeZone: "UTC" }).format(new Date(`${value}T00:00:00Z`));

export default function UpcomingUpdateClient() {
  const params = useSearchParams();
  const example = EXAMPLES.find(([value]) => value === params.get("state"))?.[0] ?? "default";
  const variant = params.get("variant") === "b" ? "b" : "a";
  const dark = params.get("mode") === "dark";
  return <Preview key={`${variant}-${example}-${dark}-${params.get("reset") ?? "0"}`} variant={variant} example={example} dark={dark} clean={params.get("clean") === "1"} />;
}

function Preview({ variant, example, dark, clean }: { variant: "a" | "b"; example: Example; dark: boolean; clean: boolean }) {
  const [state, dispatch] = useReducer(reduce, example, initialState);
  const [editor, setEditor] = useState<Row | null>(null);
  const [typed, setTyped] = useState("");
  const [date, setDate] = useState("");
  const [formError, setFormError] = useState("");
  const [ready, setReady] = useState(false);
  const seq = useRef(example === "rapid" ? 2 : example === "updating" ? 1 : 0);
  const remote = useRef<Snapshot>({ version: state.required, rows: applyChanges(state.baseline, state.changes) });
  const failureUsed = useRef(false), readFailureUsed = useRef(false);
  const timers = useRef<ReturnType<typeof setTimeout>[]>([]);
  const hidden = example === "hidden", busy = updating(state);
  const reading = figures(state.accepted.rows);
  const rows = shownRows(state);
  const unchanged = editor && date === editor.date && (hidden || Number(typed) === editor.amount);
  const href = (patch: Record<string, string>) => `/design/upcoming-update-feedback?${new URLSearchParams({ variant, state: example, mode: dark ? "dark" : "light", ...patch })}`;

  useEffect(() => {
    document.documentElement.classList.toggle("dark", dark);
    document.documentElement.style.colorScheme = dark ? "dark" : "light";
    const activeTimers = timers.current;
    const frame = requestAnimationFrame(() => setReady(true));
    return () => { cancelAnimationFrame(frame); activeTimers.forEach(clearTimeout); };
  }, [dark]);
  const later = (fn: () => void, ms: number) => timers.current.push(setTimeout(fn, ms));
  function receive(snapshot: Snapshot) { dispatch({ type: "result", snapshot }); }
  function refreshFigures() {
    const snapshot = { version: remote.current.version, rows: remote.current.rows.map(row => ({ ...row })) };
    later(() => {
      if (example === "refresh-error" && !readFailureUsed.current) { readFailureUsed.current = true; dispatch({ type: "read-failed" }); }
      else receive(snapshot);
    }, 1400);
  }
  function change(input: Omit<Change, "id">) {
    const operation: Change = { ...input, id: ++seq.current };
    dispatch({ type: "begin", change: operation });
    later(() => {
      if (example === "save-error" && !failureUsed.current) {
        failureUsed.current = true;
        dispatch({ type: "failed", id: operation.id });
        refreshFigures();
        return;
      }
      remote.current = { version: remote.current.version + 1, rows: applyChanges(remote.current.rows, [operation]) };
      dispatch({ type: "saved", id: operation.id, version: remote.current.version });
      refreshFigures();
    }, 650);
  }
  const cue = (affected: boolean) => busy && affected ? <span className={styles.updating} data-updating>Updating</span> : null;
  const affected = (account: Row["account"]) => state.changes.some(change => state.baseline.find(row => row.id === change.row)?.account === account);
  function edit(row: Row) { setEditor(row); setTyped(hidden ? "" : row.amount.toFixed(2)); setDate(row.date); setFormError(""); }
  function save() {
    if (!editor) return;
    const amount = hidden ? undefined : Number(typed);
    if ((!hidden && (!/^\d+(?:\.\d{1,2})?$/.test(typed.trim()) || !Number.isFinite(amount) || amount! <= 0 || amount! > 100_000)) || !/^\d{4}-\d{2}-\d{2}$/.test(date)) { setFormError("Enter a valid date and an amount above £0 and no more than £100,000, with up to two decimal places."); return; }
    change({ row: editor.id, kind: "edit", ...(amount === undefined ? {} : { amount }), date });
    setEditor(null);
  }

  return <main className={styles.page} data-g511-ready={ready} data-version={state.accepted.version} data-required-version={state.required} data-pending={pending(state)} data-ignored={state.ignored}>
    {!clean && <section className={styles.controls} aria-label="Design review controls">
      <Link href="/design" className={styles.link}>All design previews</Link>
      <h1>Immediate changes, settled figures</h1>
      <p>G511 review. Fictional Home and Upcoming readings shown together to compare update feedback. Both use the same local request-order simulation.</p>
      <nav className={styles.options} aria-label="Design variants"><Link href={href({ variant: "a" })} className={styles.control} aria-current={variant === "a" ? "page" : undefined}>A · Inline cue</Link><Link href={href({ variant: "b" })} className={styles.control} aria-current={variant === "b" ? "page" : undefined}>B · Previous figure</Link><Link href={href({ mode: dark ? "light" : "dark" })} className={styles.control}>{dark ? "Light theme" : "Dark theme"}</Link></nav>
      <details className={styles.examples}><summary>Examples and response controls</summary><div className={styles.exampleBody}><nav className={styles.options} aria-label="Example scenarios">{EXAMPLES.map(([value, label]) => <Link key={value} href={href({ state: value })} className={styles.control} aria-current={example === value ? "page" : undefined}>{label}</Link>)}</nav>
        <div className={styles.options}><button type="button" className={styles.control} onClick={() => receive({ version: START_VERSION - 1, rows: state.baseline })}>Deliver older figures</button><button type="button" className={styles.control} onClick={refreshFigures} disabled={pending(state)}>Deliver matching figures</button><button type="button" className={styles.control} onClick={() => window.location.reload()}>Reset example</button></div>
        <p>Local responses only. Accepted version {state.accepted.version}; newest saved change {state.required}; earlier results ignored {state.ignored}. Changes to different rows can overlap. Figures are accepted only after every save finishes and their version includes every saved change.</p>
        <p>The cash-only example has <span className={styles.money}>{money(1000, hidden)}</span> across two current accounts. The shown bills are the only requirements. No live account or API is used.</p>
      </div></details>
    </section>}

    <div className={styles.comparison} data-variant={variant}>
      <section className={styles.home} aria-label="Home reading">
        <h2 className={styles.surfaceLabel}>Home</h2>
        <div className={styles.hero} data-figure-region="left">
          <div className={styles.figureTitle}><h3>Left to spend</h3>{variant === "a" && cue(true)}</div>
          {variant === "b" && busy && <p className={styles.previous}>Previous figure</p>}
          <p className={`${styles.heroFigure} ${busy && variant === "b" ? styles.pendingFigure : ""}`} data-left-figure>{money(reading.left, hidden)}</p>
          <div className={styles.figureFoot}><span>Until 31 December</span>{variant === "b" && cue(true)}</div>
        </div>
        <div className={styles.group} aria-label="Account figures">
          <header><h3>By account</h3><span>After this month’s bills</span></header>
          {([['everyday', 'Everyday', reading.everyday], ['household', 'Household', reading.household]] as const).map(([id, name, amount]) => <div key={id} className={styles.accountRow} data-account={id}>
            <div className={styles.accountIdentity}><strong>{name}</strong><span>Northbridge</span></div>
            <div className={styles.accountFigure} data-figure-region={id}><strong className={busy && affected(id) && variant === "b" ? styles.pendingFigure : ""}>{money(amount, hidden)}</strong><div className={styles.accountStatus}>{amount < 0 ? <span className={styles.short}><span aria-hidden="true" className={styles.riskDot} />{hidden ? "Short" : <><span className={styles.money}>{money(-amount, false)}</span> short</>}</span> : <span>After bills</span>}{cue(affected(id))}</div></div>
          </div>)}
        </div>
        {busy && <p className={styles.explanation}>Figures are from before your latest change while Sorted updates them.</p>}
      </section>

      <section className={styles.upcoming} aria-labelledby="upcoming-title">
        <div className={styles.sectionHeading}><h2 id="upcoming-title">Upcoming</h2><p>1–31 December 2026</p></div>
        <div className={styles.group} data-payments>
          {rows.length ? rows.map(row => {
            const saving = state.changes.some(change => change.row === row.id && change.version === undefined);
            const edited = state.changes.some(change => change.row === row.id);
            return <div key={row.id} className={styles.payment} data-row={row.id} data-edited={edited}>
              <div className={styles.rowTop}><div><strong>{row.name}</strong><p>{day(row.date)} · {row.account === "everyday" ? "Everyday" : "Household"}</p></div><strong className={styles.money}>{money(row.amount, hidden)}</strong></div>
              <div className={styles.rowActions}>{edited && <span className={styles.edited}>Changed</span>}<button type="button" className={styles.textButton} disabled={saving} onClick={() => edit(row)} aria-label={`Edit ${row.name}`}>Edit</button><button type="button" className={styles.textButton} disabled={saving} onClick={() => change({ row: row.id, kind: "dismiss" })} aria-label={`Dismiss ${row.name} for this month`}>Dismiss this month</button></div>
            </div>;
          }) : <p className={styles.empty}>No payments left in this example period.</p>}
        </div>
        {state.error && <div className={styles.feedback} role="status"><p>{state.error}</p>{state.readError && <button type="button" className={styles.textButton} onClick={refreshFigures}>Try updating figures</button>}</div>}
        <p className={styles.status} role="status">{state.error ? state.message : busy ? "The row change is shown. Updating the affected figures." : state.message}</p>
      </section>
    </div>

    {editor && <SheetFrame title={`Edit ${editor.name}`} onClose={() => setEditor(null)} footer={<div className={styles.sheetActions}><button type="button" className={styles.secondary} onClick={() => setEditor(null)}>Cancel</button><button type="button" className={styles.primary} disabled={Boolean(unchanged)} onClick={save}>Save change</button></div>}>
      <div className={styles.editor}><p>Change this prediction for this month. This does not change your bank instructions.</p><label htmlFor="g511-amount">Amount (£)</label><input id="g511-amount" name="amount" inputMode="decimal" autoComplete="off" value={typed} onChange={event => setTyped(event.target.value)} disabled={hidden} placeholder={hidden ? "Amount hidden" : "0.00"} className={styles.input} />{hidden && <p>Show balances to change the amount. You can still change its date.</p>}<label htmlFor="g511-date">Expected date</label><DateField id="g511-date" mode="day" label="Expected date" value={date} onChange={setDate} today="2026-12-05" themeClass={dark ? "dark" : undefined} />{formError && <p role="alert"><MoneyText text={formError} /></p>}</div>
    </SheetFrame>}
  </main>;
}
