import { execFileSync } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { buildAutoEntries, listVersionTags } from "./generate-changelog.mjs";

// A throwaway repository tagged the way this one is: per-component tags,
// plus a bare v* tag that must not count as a frontend release.
let repo;

// A git hook (pre-commit runs the suite) exports GIT_INDEX_FILE and the
// like, which would point these git calls at the outer repository.
const savedGitEnv = {};

function git(...args) {
  execFileSync("git", args, { cwd: repo, stdio: "ignore" });
}

function commit(subject, date) {
  execFileSync(
    "git",
    ["commit", "--allow-empty", "--no-gpg-sign", "-q", "-m", subject],
    {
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
    },
  );
}

beforeAll(() => {
  for (const key of Object.keys(process.env)) {
    if (key.startsWith("GIT_")) {
      savedGitEnv[key] = process.env[key];
      delete process.env[key];
    }
  }
  repo = mkdtempSync(join(tmpdir(), "changelog-test-"));
  git("init", "-q");
  commit("feat: first screen", "2026-01-01");
  git("tag", "frontend/v0.1.0");
  commit("fix(backend): token refresh", "2026-01-02");
  git("tag", "backend/v1.0.0");
  commit("feat: sort menu", "2026-01-03");
  git("tag", "frontend/v0.2.0");
  commit("ci: cache trivy", "2026-01-04");
  git("tag", "v9.9.9");
  commit("feat: theme toggle", "2026-01-05");
});

afterAll(() => {
  if (repo) rmSync(repo, { recursive: true, force: true });
  Object.assign(process.env, savedGitEnv);
});

describe("generate-changelog", () => {
  it("lists only frontend tags, newest first", () => {
    expect(listVersionTags(repo)).toEqual([
      "frontend/v0.2.0",
      "frontend/v0.1.0",
    ]);
  });

  it("groups commits under frontend versions", () => {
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
    git("tag", "-d", "frontend/v0.1.0", "frontend/v0.2.0");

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
