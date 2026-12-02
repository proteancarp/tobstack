import "@testing-library/jest-dom/vitest";

// jsdom lacks layout APIs React Flow relies on.
class RO {
  observe() {}
  unobserve() {}
  disconnect() {}
}
globalThis.ResizeObserver = globalThis.ResizeObserver ?? (RO as unknown as typeof ResizeObserver);
if (!("DOMMatrixReadOnly" in globalThis)) {
  class M { m22 = 1; constructor(_?: string) {} }
  (globalThis as unknown as Record<string, unknown>).DOMMatrixReadOnly = M;
}

// findBy*/waitFor default to 1 s, which is too short for heavy renders under load.
import { configure } from "@testing-library/react";
configure({ asyncUtilTimeout: 10000 });

// CodeMirror measures text with Range geometry, which jsdom does not implement.
if (typeof Range !== "undefined" && !Range.prototype.getClientRects) {
  Range.prototype.getClientRects = () => ({ length: 0, item: () => null, [Symbol.iterator]: function* () {} }) as unknown as DOMRectList;
  Range.prototype.getBoundingClientRect = () => new DOMRect(0, 0, 0, 0);
}
