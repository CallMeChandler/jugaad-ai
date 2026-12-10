import { create } from "zustand";

export type Route =
  | { name: "home" }
  | { name: "new-session"; mode?: "practice" | "authorized_live" | "restricted" }
  | { name: "session"; sessionId: string }
  | { name: "practice" }
  | { name: "mock"; sessionId: string }
  | { name: "knowledge" }
  | { name: "history" }
  | { name: "settings" };

interface Nav {
  route: Route;
  go: (r: Route) => void;
}

export const useNav = create<Nav>()((set) => ({
  route: { name: "home" },
  go: (route) => set({ route }),
}));
