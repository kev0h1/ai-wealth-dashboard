/** The selected statement identity accompanies an amount write without
 * changing its server body or leaking across concurrent async operations. */
export type UpcomingMutationTarget = { key: string; date: string };
let target: UpcomingMutationTarget | undefined;

export function currentUpcomingMutationTarget(): UpcomingMutationTarget | undefined { return target; }

export function withUpcomingMutationTarget<T>(next: UpcomingMutationTarget | undefined, operation: () => T): T {
  const previous = target;
  target = next;
  try { return operation(); } finally { target = previous; }
}
