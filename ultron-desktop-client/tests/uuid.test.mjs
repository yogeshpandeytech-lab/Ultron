import assert from "node:assert/strict";
import { createUUID } from "../src/lib/id.ts";

const originalCrypto = globalThis.crypto;
try {
  Object.defineProperty(globalThis, "crypto", {
    configurable: true,
    value: {
      getRandomValues(bytes) {
        bytes.fill(0);
        return bytes;
      },
    },
  });

  assert.equal(createUUID(), "00000000-0000-4000-8000-000000000000");
} finally {
  Object.defineProperty(globalThis, "crypto", {
    configurable: true,
    value: originalCrypto,
  });
}

console.log("PASS: createUUID generates a v4 UUID when randomUUID is unavailable");
