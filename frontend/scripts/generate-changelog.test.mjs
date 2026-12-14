import { execFileSync } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { buildAutoEntries, listVersionTags } from "./generate-changelog.mjs";

// Each test gets its own throwaway repository, tagged the way this one is:
// per-component tags, plus a bare v* tag that must not count as a frontend
// release.
let repo;
const savedGitEnv = {};

// A git hook (pre-commit runs the suite) exports GIT_INDEX_FILE and the
// like, which would point these git calls at the outer repository; and a
// developer's own config (hooks, tag or commit signing, log options) must
// not reach the throwaway repository either. Both apply to the generator's
// git calls too, since they inherit process.env.
function isolateGit() {
  for (const key of Object.keys(process.env)) {
    if (key.startsWith("GIT_")) {
      savedGitEnv[key] = process.env[key];
      delete process.env[key];
    }
  }
  process.env.GIT_CONFIG_GLOBAL = "/dev/null";
  process.env.GIT_CONFIG_NOSYSTEM = "1";
}

function restoreGit() {
  for (const key of Object.keys(process.env)) {
    if (key.startsWith("GIT_")) delete process.env[key];
  }
  Object.assign(process.env, savedGitEnv);
}

function git(...args) {
  execFileSync("git", args, { cwd: repo, stdio: "ignore" });
}

function commit(subject, date) {
  execFileSync("git", ["commit", "--allow-empty", "-q", "-m", subject], {
    cwd: repo,
    stdio: "ignore",
    env: {
      ...process.env,
      GIT_AUTHOR_NAME: "Test",
      GIT_AUTHOR_EMAIL: "test@example.invalid",
      GIT_COMMITTER_NAME: "Test",
      GIT_COMMITTER_EMAIL: "test@example.invalid",
      GIT_AUTHOR_DATE: `${date}T12:00:00Z`,
      GIT_COMMITTER_DATE: `${date}T12:00:00Z`,
    },
  });
}

function makeRepo({ frontendTags }) {
  repo = mkdtempSync(join(tmpdir(), "changelog-test-"));
  git("init", "-q");
  commit("feat: first screen", "2026-01-01");
  if (frontendTags) git("tag", "frontend/v0.1.0");
  commit("fix(backend): token refresh", "2026-01-02");
  git("tag", "backend/v1.0.0");
  commit("feat: sort menu", "2026-01-03");
  if (frontendTags) git("tag", "frontend/v0.2.0");
  commit("ci: cache trivy", "2026-01-04");
  git("tag", "v9.9.9");
  commit("feat: theme toggle", "2026-01-05");
}

beforeEach(isolateGit);

afterEach(() => {
  if (repo) rmSync(repo, { recursive: true, force: true });
  repo = undefined;
  restoreGit();
});

describe("generate-changelog", () => {
  it("lists only frontend tags, newest first", () => {
    makeRepo({ frontendTags: true });

    expect(listVersionTags(repo)).toEqual([
      "frontend/v0.2.0",
      "frontend/v0.1.0",
    ]);
  });

  it("groups commits under frontend versions", () => {
    makeRepo({ frontendTags: true });

    expect(buildAutoEntries(repo)).toEqual([
      {
        version: "Unreleased",
        date: "",
        highlights: ["Theme toggle.", "Cache trivy."],
      },
      {
        version: "0.2.0",
        date: "2026-01-03",
        highlights: ["Sort menu.", "Token refresh."],
      },
      { version: "0.1.0", date: "2026-01-01", highlights: ["First screen."] },
    ]);
  });

  it("puts everything under Unreleased when there is no frontend tag", () => {
    makeRepo({ frontendTags: false });

    expect(buildAutoEntries(repo)).toEqual([
      {
        version: "Unreleased",
        date: "",
        highlights: [
          "Theme toggle.",
          "Cache trivy.",
          "Sort menu.",
          "Token refresh.",
          "First screen.",
        ],
      },
    ]);
  });
});
