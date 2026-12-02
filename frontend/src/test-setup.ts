// Registers @testing-library/jest-dom matchers (toBeInTheDocument, etc.)
// with Vitest's expect. Safe to load under the node environment too — it
// only extends expect; the matchers are used by the jsdom component tests.
import "@testing-library/jest-dom/vitest";

// Vitest's jsdom environment exposes the JSDOM instance as a global; it is
// absent under the node environment.
declare const jsdom:
  | { window: { localStorage: Storage; sessionStorage: Storage } }
  | undefined;

// Node >= 25 defines its own `localStorage` and `sessionStorage` globals;
// its `localStorage` is undefined unless Node runs with --localstorage-file.
// Vitest's jsdom environment leaves any global Node already defines in
// place, so without this the jsdom tests see Node's storage, not jsdom's.
if (typeof jsdom !== "undefined") {
  for (const key of ["localStorage", "sessionStorage"] as const) {
    Object.defineProperty(globalThis, key, {
      value: jsdom.window[key],
      configurable: true,
      writable: true,
    });
  }
}
