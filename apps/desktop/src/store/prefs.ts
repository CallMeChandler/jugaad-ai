/** Non-sensitive UI preferences, persisted locally. No content is stored here. */
import { create } from "zustand";
import { persist } from "zustand/middleware";

export type Theme = "auto" | "dark" | "light";

interface Prefs {
  theme: Theme;
  fontScale: number;
  reducedMotion: boolean;
  transcriptCollapsed: boolean;
  /** Native input device id (cpal "host:device"); null = system default. */
  micDeviceId: string | null;
  /** Output monitor to capture as system audio ("pulseaudio:<sink>.monitor"); null = none chosen. */
  systemDeviceId: string | null;
  setTheme: (t: Theme) => void;
  setFontScale: (n: number) => void;
  setReducedMotion: (b: boolean) => void;
  toggleTranscript: () => void;
  setMicDevice: (id: string | null) => void;
  setSystemDevice: (id: string | null) => void;
}

export const FONT_SCALES = [0.875, 1, 1.125, 1.25, 1.5, 2] as const;

export const usePrefs = create<Prefs>()(
  persist(
    (set) => ({
      theme: "auto",
      fontScale: 1,
      reducedMotion: false,
      transcriptCollapsed: false,
      micDeviceId: null,
      systemDeviceId: null,
      setTheme: (theme) => set({ theme }),
      setFontScale: (fontScale) => set({ fontScale: Math.min(2, Math.max(0.875, fontScale)) }),
      setReducedMotion: (reducedMotion) => set({ reducedMotion }),
      toggleTranscript: () => set((s) => ({ transcriptCollapsed: !s.transcriptCollapsed })),
      setMicDevice: (micDeviceId) => set({ micDeviceId }),
      setSystemDevice: (systemDeviceId) => set({ systemDeviceId }),
    }),
    { name: "jugaad.prefs.v1" },
  ),
);

export function applyPrefsToDocument(
  p: Pick<Prefs, "theme" | "fontScale" | "reducedMotion">,
): void {
  const root = document.documentElement;
  root.dataset.theme = p.theme;
  root.dataset.reducedMotion = String(p.reducedMotion);
  root.style.setProperty("--j-font-scale", String(p.fontScale));
}

/** Both webviews share these local preferences, including while Presenter is already open. */
export function bindAppearancePreferences(): () => void {
  applyPrefsToDocument(usePrefs.getState());
  const unsubscribe = usePrefs.subscribe(applyPrefsToDocument);
  const sync = (event: StorageEvent) => {
    if (event.key === usePrefs.persist.getOptions().name && event.storageArea === localStorage) {
      void usePrefs.persist.rehydrate();
    }
  };
  window.addEventListener("storage", sync);
  return () => {
    window.removeEventListener("storage", sync);
    unsubscribe();
  };
}
