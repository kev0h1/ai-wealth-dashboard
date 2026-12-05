"use client";

import { useEffect, useId, useState, type FormEvent, type ReactNode } from "react";
import { api, type CardStatementBill } from "@/lib/api";
import { usePreferences } from "@/components/PreferencesContext";
import { BalancesHiddenContext } from "@/lib/balancesHidden";
import { invalidateVerdictCache } from "@/lib/verdictCache";
import { withUpcomingMutationTarget } from "@/lib/upcomingMutationContext";
import { StatementAmountEntry, StatementWorking, canEnterStatementAmount, parseStatementAmount } from "@/components/card-settings/StatementAmountEntry";
import { DateField } from "@/components/DatePicker";
import cardStyles from "@/components/card-settings/CardSettings.module.css";
import { EditorActions, EditorError, useEditorRequest, validDate } from "./editorSupport";

export type CardBillServices = Pick<typeof api, "getCardTerms" | "saveCardStatementAmount" | "clearCardStatementAmount"> & Partial<Pick<typeof api, "editUpcoming">>;
export type CardBillAmountEditProps = {
  cardId: string;
  onCancel(): void;
  /** Where to go after a successful change; defaults to onCancel (one step back). */
  onDone?: () => void;
  onSaved(): void | Promise<void>;
  services?: CardBillServices;
  renderActions?: (actions: ReactNode) => ReactNode;
  /** Design previews and tests render without the preferences provider. */
  hiddenOverride?: boolean;
  /** The bill when the caller already has it (tests and previews); otherwise it is loaded. */
  initialBill?: CardStatementBill | null;
  /** Stable selected statement key, never reconstructed from a newer statement. */
  statementKey?: string | null;
  /** Immutable original occurrence date from the selected payment, never the editable due-date draft. */
  statementOccurrenceDate?: string | null;
  /** The selected payment's effective due date, including an existing one-off override. */
  initialDueDate?: string | null;
};

/** G444: Edit on a defined card bill is the statement amount for this statement only, never the generic prediction editor. */
export function CardBillAmountEdit({ cardId, onCancel, onDone, onSaved, services = api, renderActions, hiddenOverride, initialBill, statementKey, statementOccurrenceDate, initialDueDate }: CardBillAmountEditProps) {
  const formId = useId();
  const prefs = usePreferences();
  const hidden = hiddenOverride ?? (prefs.hideNetWorth || !prefs.preferencesReady);
  const request = useEditorRequest();
  const [bill, setBill] = useState<CardStatementBill | null | undefined>(initialBill);
  const [typed, setTyped] = useState<string | null>(null);
  const [dueDate, setDueDate] = useState<string | null>(initialDueDate ?? null);
  const [amountSaved, setAmountSaved] = useState(false);
  const [dateSaved, setDateSaved] = useState(false);
  const [statementExpired, setStatementExpired] = useState(false);
  useEffect(() => {
    if (initialBill !== undefined) return;
    let live = true;
    services.getCardTerms().then((r) => { if (live) setBill(r.cards.find((c) => c.account_id === cardId)?.statement_bill ?? null); }).catch(() => { if (live) setBill(null); });
    return () => { live = false; };
  }, [cardId, services, initialBill]);
  const finish = async () => { invalidateVerdictCache(); await onSaved(); };
  const selectedStatementValid = Boolean(!statementExpired && bill && (!statementKey || statementKey === `card-statement:${cardId}:${bill.statement_close}`));
  const canSaveAmount = selectedStatementValid && !hidden && canEnterStatementAmount(bill) && Boolean(typed?.trim()) && !amountSaved;
  const selectedKeyMatches = Boolean(selectedStatementValid && bill && statementKey === `card-statement:${cardId}:${bill.statement_close}`);
  const mutationTarget = selectedKeyMatches && validDate(statementOccurrenceDate ?? "") ? { key: statementKey!, date: statementOccurrenceDate! } : undefined;
  const canEditDate = Boolean(services.editUpcoming && selectedKeyMatches && bill?.status !== "paid" && validDate(statementOccurrenceDate ?? "") && statementOccurrenceDate === bill?.payment_due && validDate(initialDueDate ?? ""));
  const canSaveDate = Boolean(canEditDate && validDate(dueDate ?? "") && dueDate !== initialDueDate && !dateSaved);
  const canSave = canSaveAmount || canSaveDate;
  async function forSelectedStatement<T>(operation: () => Promise<T>): Promise<T> {
    try { return await operation(); }
    catch (error) {
      if (error && typeof error === "object" && "status" in error && error.status === 409) setStatementExpired(true);
      throw error;
    }
  }
  function save(event: FormEvent) {
    event.preventDefault();
    if (request.needsRefresh) { void request.retryRefresh(); return; }
    // Only a figure the person typed is saved. The prefilled estimate is shown, never submitted, and nothing is saved while balances are hidden.
    if (!canSave || !bill) return;
    const value = canSaveAmount ? parseStatementAmount(typed ?? "") : null;
    if (canSaveAmount && value == null) { request.setError("Enter an amount above £0 and no more than £100,000."); return; }
    void request.run(async () => {
      if (value != null) { await withUpcomingMutationTarget(mutationTarget, () => forSelectedStatement(() => statementKey ? services.saveCardStatementAmount(cardId, value, bill.statement_close) : services.saveCardStatementAmount(cardId, value))); setAmountSaved(true); }
      if (canSaveDate) {
        try { await services.editUpcoming!({ key: statementKey!, date: statementOccurrenceDate!, new_date: dueDate!, scope: "one" }); setDateSaved(true); }
        catch (error) { if (value != null) await finish(); throw error; }
      }
    }, onDone ?? onCancel, "The changes could not be saved. Your drafts are still here. Try again.", finish);
  }
  const clear = () => { if (!selectedStatementValid) return; void request.run(() => withUpcomingMutationTarget(mutationTarget, () => forSelectedStatement(() => statementKey ? services.clearCardStatementAmount(cardId, bill?.statement_close) : services.clearCardStatementAmount(cardId))), onDone ?? onCancel, "The amount could not be cleared. Try again.", finish); };
  const note = "text-xs leading-5 text-slate-600 dark:text-slate-400";
  const unavailableMessage = bill?.payment_method !== "full" ? "This card bill is not paid in full from a statement, so there is no statement amount to enter here." : "This card bill is not available to edit.";
  return <BalancesHiddenContext.Provider value={hidden}><form id={formId} onSubmit={save} className="space-y-6">
    <div><h3 className="text-sm font-semibold">Card bill</h3><p className={`mt-1 ${note}`}>This is the card bill, not a second payment to add to it. It does not change a bank payment, and the payment still counts as paid when it leaves your account.</p></div>
    {bill === undefined && <p role="status" className={note}>Loading the card bill…</p>}
    {bill === null && <p role="alert" className="text-sm leading-6">We could not load this card bill. It has not been changed.</p>}
    {bill && !selectedStatementValid && <p role="alert" className="text-sm leading-6">This statement is no longer available to edit. Refresh Upcoming and choose the current bill.</p>}
    {bill && selectedStatementValid && !canEnterStatementAmount(bill) && !canEditDate && <p className="text-sm leading-6">{unavailableMessage}</p>}
    {bill && selectedStatementValid && (canEnterStatementAmount(bill) || canEditDate) && <div className={`${cardStyles.surface} space-y-4`}>
      <fieldset disabled={request.busy || request.needsRefresh} className="min-w-0 space-y-4">
        {canEnterStatementAmount(bill) && <><StatementAmountEntry bill={bill} hidden={hidden} disabled={request.busy} value={typed} onChange={(value) => { setTyped(value); setAmountSaved(false); }} />
          {bill.user_entered && <button type="button" onClick={clear} className={cardStyles.link}>Clear my amount</button>}</>}
      </fieldset>
      {canEnterStatementAmount(bill) && <StatementWorking bill={bill} hidden={hidden} />}
      {canEditDate && <div className="border-t border-slate-200 pt-4 dark:border-slate-700"><label className="block text-sm font-semibold" htmlFor={`${formId}-due-date`}>Due date for this payment</label><p id={`${formId}-due-date-help`} className={`mt-1 ${note}`}>This payment only. It clears when the next statement is available.</p><DateField id={`${formId}-due-date`} mode="day" label="Due date for this payment" title="Due date for this payment" value={dueDate ?? ""} onChange={(value) => { setDueDate(value); setDateSaved(false); }} required disabled={request.busy || request.needsRefresh} className="mt-2" describedBy={`${formId}-due-date-help`} /></div>}
    </div>}
    <EditorError message={statementExpired ? "" : request.error} />
    {amountSaved && !dateSaved && request.error && !request.needsRefresh && canSaveDate && <p className={note}>Statement amount saved. Retry saves the due date only.</p>}
    <EditorActions formId={formId} busy={request.busy} needsRefresh={request.needsRefresh} saveDisabled={!canSave && !request.needsRefresh} onCancel={onCancel} renderActions={renderActions} />
  </form></BalancesHiddenContext.Provider>;
}
