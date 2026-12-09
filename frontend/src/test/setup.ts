import "@testing-library/jest-dom/vitest";
import { configure } from "@testing-library/react";

// findBy*/waitFor default to 1s; with ~40 files rendering in parallel the Agent page (several queries) can take longer, which made
// tests fail at random on a loaded machine. A wrong result still fails; only the wait for a slow-but-correct render is longer.
configure({ asyncUtilTimeout: 5000 });
