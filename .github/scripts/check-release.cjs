// Run Release Please against local Git history and a read-only GitHub fixture.
const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const { readFileSync } = require("node:fs");
const { Manifest } = require("release-please");

const read = (path) => readFileSync(path, "utf8");
const config = JSON.parse(read("release-please-config.json"));
const manifestFile = ".release-please-manifest.json";
const initialCommits = execFileSync(
  "git", ["log", "-3", "--format=%H %s", "ea56669ef77ac63383b31c171727030c602b6181"],
  { encoding: "utf8" },
).trim().split("\n").map(line => ({ sha: line.slice(0, 40), message: line.slice(41) }));
assert.equal(initialCommits.at(-1).sha, config["bootstrap-sha"]);

async function check(previous, expected, commits) {
  const versions = { ".": previous };
  const pyproject = read("pyproject.toml").replace(
    /^version = ".*"$/m, `version = "${previous === "0.0.0" ? "0.1.0" : previous}"`,
  );
  const github = {
    repository: { owner: "ieasybooks", repo: "yoom.ly", defaultBranch: "main" },
    async getFileJson(path) {
      if (path === manifestFile) return versions;
      assert.equal(path, "release-please-config.json");
      return config;
    },
    async getFileContentsOnBranch(path) {
      assert.equal(path, "pyproject.toml");
      return { parsedContent: pyproject };
    },
    async findFilesByFilenameAndRef() { return []; },
    async *releaseIterator() {},
    async *tagIterator() {
      if (previous !== "0.0.0") yield { name: `v${previous}`, sha: "a".repeat(40) };
    },
    async *mergeCommitIterator() {
      for (const commit of commits) yield { ...commit, files: ["src/yoomly/serve.py"] };
      yield { sha: "a".repeat(40), message: "chore: release", files: [manifestFile] };
    },
  };
  const manifest = await Manifest.fromManifest(github, "main");
  const prs = await manifest.buildPullRequests();
  assert.equal(prs.length, 1);
  const [pr] = prs;
  assert.equal(pr.headRefName, "release-please--branches--main");
  assert.equal(pr.version.toString(), expected);
  function update(path, contents) {
    return pr.updates.find(change => change.path === path).updater.updateContent(contents);
  }
  assert.equal(JSON.parse(update(manifestFile, JSON.stringify(versions)))["."], expected);
  assert.ok(update("pyproject.toml", pyproject).includes(`version = "${expected}"`));
  const changelog = update("CHANGELOG.md", "");
  if (previous === "0.0.0") {
    assert.match(changelog, /offline Yoomly library/);
    assert.match(changelog, /bilingual live editor/);
  }
  console.log(`Verified release from ${previous} to ${expected}`);
}

async function main() {
  await check("0.0.0", "0.1.0", initialCommits);
  await check("0.1.0", "0.1.1", [{ sha: "b".repeat(40), message: "fix: correct a typo" }]);
  await check("0.1.1", "0.2.0", [{ sha: "c".repeat(40), message: "feat!: change the API" }]);
}

main().catch(error => { console.error(error); process.exitCode = 1; });
