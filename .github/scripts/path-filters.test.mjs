// The CI workflow's path filters, with the changes each must catch and the
// changes it may skip. Reads the filters straight out of the workflow and
// matches each case the way the filter action does (picomatch with
// `dot: true`, ANDing a filter's patterns under `predicate-quantifier:
// every`, ORing them otherwise), so a filter edit that breaks a case fails
// here before CI trusts it.
//
// Run: node .github/scripts/path-filters.test.mjs [WORKFLOW]   (needs `npm ci` in
// frontend/, whose picomatch it borrows; the action bundles picomatch 2,
// which matches these globs the same way).
//
// Each case lists every filter the path must match. `all`, the count every
// job keeps for its fallback, is implied for every case and not written.
// Every filter must appear in at least one case, so a new filter needs one.

import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'

const require = createRequire(new URL('../../frontend/package.json', import.meta.url))

let picomatch
try {
  picomatch = require('picomatch')
} catch (err) {
  if (err.code !== 'MODULE_NOT_FOUND') throw err

  console.error(
    'path-filters.test.mjs: picomatch is not installed in frontend/node_modules.\n' +
      'Run `npm ci` in frontend/ (a fresh worktree has none), then run this again.',
  )
  process.exit(1)
}

const cases = {
  build: [
    // must catch
    ['backend/app/main.py', ['backend']],
    ['frontend/src/App.tsx', ['frontend']],
    ['frontend/Dockerfile', ['frontend']],
    ['.github/workflows/ci.yml', ['workflow']],
    ['.github/scripts/scan-scope', ['scripts']],
    ['.github/scanners/Dockerfile', ['scanners']],
    // may skip
    ['docs/CI.md', []],
    ['README.md', []],
  ],
  semgrep: [
    // must catch: Semgrep reads every tracked file but test directories
    ['backend/app/main.py', ['scanned']],
    ['frontend/src/App.tsx', ['scanned']],
    ['frontend/src/App.test.tsx', ['scanned']],
    ['.github/workflows/ci.yml', ['scanned']],
    ['.github/scripts/scan-scope', ['scanned']],
    ['.github/scanners/Dockerfile', ['scanned']],
    ['docker/docker-compose.yml', ['scanned']],
    ['scripts/setup-ssl.sh', ['scanned']],
    ['examples/docker-compose.yml', ['scanned']],
    ['.env.example', ['scanned']],
    ['README.md', ['scanned']],
    ['docs/CI.md', ['scanned']],
    ['.zap/baseline-rules.tsv', ['scanned']],
    // may skip
    ['backend/tests/test_api_auth.py', []],
  ],
  dast: [
    // must catch
    ['backend/app/main.py', ['backend']],
    ['frontend/src/App.tsx', ['frontend']],
    ['docker/docker-compose.yml', ['docker']],
    ['.zap/baseline-rules.tsv', ['zap']],
    ['.github/workflows/ci.yml', ['workflow']],
    ['.github/scripts/scan-scope', ['scripts']],
    ['.github/scanners/Dockerfile', ['scanners']],
    // may skip
    ['docs/CI.md', []],
    ['.github/dependabot.yml', []],
  ],
}

//----------------------------------------------------------------------------
// The filters of each job, keyed by job id: {quantifier, filters: {name:
// [patterns]}}. Only the subset of YAML the workflow's `filters: |` blocks
// use is read; anything else in a block is an error, not a silent skip.
function readFilters(path) {
  const lines = readFileSync(path, 'utf8').split('\n')
  const jobs = {}
  let job = null

  for (let i = 0; i < lines.length; i++) {
    const jobMatch = lines[i].match(/^ {2}([a-z][\w-]*):\s*$/)

    if (jobMatch) {
      job = jobMatch[1]
      continue
    }

    const quant = lines[i].match(/^\s+predicate-quantifier:\s*(\S+)/)

    if (quant && job) {
      jobs[job] ??= { quantifier: 'some', filters: {} }
      jobs[job].quantifier = quant[1]
      continue
    }

    const block = lines[i].match(/^(\s+)filters:\s*\|\s*$/)

    if (!block || !job) continue

    jobs[job] ??= { quantifier: 'some', filters: {} }
    const indent = block[1].length
    let name = null

    for (i++; i < lines.length; i++) {
      const line = lines[i]

      if (line.trim() === '' || line.trim().startsWith('#')) continue

      if (line.search(/\S/) <= indent) {
        i--
        break
      }

      const key = line.match(/^\s+([\w-]+):\s*$/)
      const item = line.match(/^\s+-\s*(['"])(.*)\1\s*$/)

      if (key) {
        name = key[1]
        jobs[job].filters[name] = []
      } else if (item && name) {
        jobs[job].filters[name].push(item[2])
      } else {
        throw new Error(`${path}:${i + 1}: unreadable filter line: ${line}`)
      }
    }
  }

  return jobs
}

//----------------------------------------------------------------------------
function matching(spec, file) {
  return Object.entries(spec.filters)
    .filter(([, patterns]) => {
      const hits = patterns.map((p) => picomatch(p, { dot: true })(file))
      return spec.quantifier === 'every' ? hits.every(Boolean) : hits.some(Boolean)
    })
    .map(([name]) => name)
    .sort()
}

//----------------------------------------------------------------------------
// A workflow path may be given, to try a filter edit on a copy.
const jobs = readFilters(process.argv[2] ?? new URL('../workflows/ci.yml', import.meta.url))
let failures = 0

for (const [job, list] of Object.entries(cases)) {
  const spec = jobs[job]

  if (!spec || Object.keys(spec.filters).length === 0) {
    console.log(`FAIL ${job}: no path filters found in the workflow`)
    failures++
    continue
  }

  const covered = new Set(['all'])

  for (const [file, expected] of list) {
    const want = [...expected, 'all'].sort()
    const got = matching(spec, file)
    const ok = JSON.stringify(got) === JSON.stringify(want)

    want.forEach((name) => covered.add(name))
    console.log(`${ok ? 'ok  ' : 'FAIL'} ${job}: ${file} -> ${got.join(', ') || 'nothing'}`)

    if (!ok) {
      console.log(`     expected: ${want.join(', ')}`)
      failures++
    }
  }

  for (const name of Object.keys(spec.filters)) {
    if (!covered.has(name)) {
      console.log(`FAIL ${job}: filter '${name}' has no case that must match it`)
      failures++
    }
  }
}

for (const job of Object.keys(jobs)) {
  if (!(job in cases)) {
    console.log(`FAIL ${job}: has path filters but no cases here`)
    failures++
  }
}

if (failures) {
  console.log(`${failures} failure(s)`)
  process.exit(1)
}
