"use client";

import { useSyncExternalStore } from "react";
import { EMPTY_UPCOMING_UPDATES, upcomingUpdates } from "./upcomingUpdates";

export function useUpcomingUpdates() {
  return useSyncExternalStore(upcomingUpdates.subscribe, upcomingUpdates.snapshot, () => EMPTY_UPCOMING_UPDATES);
}
