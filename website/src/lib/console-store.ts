/** Client-side UI state for the console (active view, drawer target). */
import { create } from "zustand";

export type ViewId =
  | "dashboard"
  | "models"
  | "keys"
  | "routing"
  | "metrics"
  | "health"
  | "logs"
  | "config"
  | "settings";

interface ConsoleUiState {
  view: ViewId;
  setView: (view: ViewId) => void;
  sidebarOpen: boolean;
  setSidebarOpen: (open: boolean) => void;
}

export const useConsoleUi = create<ConsoleUiState>((set) => ({
  view: "dashboard",
  setView: (view) => set({ view, sidebarOpen: false }),
  sidebarOpen: false,
  setSidebarOpen: (sidebarOpen) => set({ sidebarOpen }),
}));
