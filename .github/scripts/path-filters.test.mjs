// The CI workflow's path filters, with the changes each must catch and the
// changes it may skip. Reads the filters straight out of the workflow and
// matches each case the way the filter action does (picomatch with
// `dot: true`, ANDing a filter's patterns under `predicate-quantifier:
// every`, ORing them otherwise), so a filter edit that breaks a case fails
// here before CI trusts it. Also checks that each scan's SCANS line ORs the
// filters listed for it (`scans`, below).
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
    ['frontend/test/setup.ts', []],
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

// Each job's scope step turns the filters into scans through its SCANS
// lines, `name=${{ <filter> == 'true' || ... }}`. These are the filters
// each scan must OR, so a filter the cases above verify cannot silently
// drop out of the scan it feeds, and a misspelt filter (an output that
// does not exist reads as '' and never matches) fails here.
const scans = {
  build: {
    backend: ['backend', 'scanners', 'scripts', 'workflow'],
    frontend: ['frontend', 'scanners', 'scripts', 'workflow'],
  },
  semgrep: {
    semgrep: ['scanned'],
  },
  dast: {
    dast: ['backend', 'docker', 'frontend', 'scanners', 'scripts', 'workflow', 'zap'],
  },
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
      jobs[job] ??= { quantifier: 'some', filters: {}, scans: {} }
      jobs[job].quantifier = quant[1]
      continue
    }

    const scansBlock = lines[i].match(/^(\s+)SCANS:\s*\|\s*$/)

    if (scansBlock && job) {
      jobs[job] ??= { quantifier: 'some', filters: {}, scans: {} }
      const indent = scansBlock[1].length

      for (i++; i < lines.length && lines[i].search(/\S/) > indent; i++) {
        const scan = lines[i].match(/^\s+([\w-]+)=\$\{\{\s*(.*?)\s*\}\}\s*$/)

        if (!scan) throw new Error(`${path}:${i + 1}: unreadable SCANS line: ${lines[i]}`)

        jobs[job].scans[scan[1]] = scan[2]
      }

      i--
      continue
    }

    const block = lines[i].match(/^(\s+)filters:\s*\|\s*$/)

    if (!block || !job) continue

    jobs[job] ??= { quantifier: 'some', filters: {}, scans: {} }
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

//----------------------------------------------------------------------------
// Each scan's expression must be an OR of `steps.changes.outputs.<filter>
// == 'true'` terms over exactly the filters listed for it in `scans`.
const term = /^steps\.changes\.outputs\.([\w-]+) == 'true'$/

for (const [job, want] of Object.entries(scans)) {
  const got = jobs[job]?.scans ?? {}
  const used = new Set()

  for (const name of new Set([...Object.keys(want), ...Object.keys(got)])) {
    if (!(name in got)) {
      console.log(`FAIL ${job}: scan '${name}' has no SCANS line in the workflow`)
      failures++
      continue
    }

    if (!(name in want)) {
      console.log(`FAIL ${job}: SCANS line '${name}' has no entry in scans here`)
      failures++
      continue
    }

    const terms = got[name].split(/\s*\|\|\s*/).map((t) => t.match(term))

    if (terms.some((t) => !t)) {
      console.log(`FAIL ${job}: scan '${name}' is not an OR of filter outputs: ${got[name]}`)
      failures++
      continue
    }

    const filters = terms.map((t) => t[1]).sort()
    const ok = JSON.stringify(filters) === JSON.stringify([...want[name]].sort())

    filters.forEach((f) => used.add(f))
    console.log(`${ok ? 'ok  ' : 'FAIL'} ${job}: scan ${name} <- ${filters.join(', ')}`)

    if (!ok) {
      console.log(`     expected: ${[...want[name]].sort().join(', ')}`)
      failures++
    }

    for (const f of filters) {
      if (!(f in (jobs[job]?.filters ?? {})) || f === 'all') {
        console.log(`FAIL ${job}: scan '${name}' reads '${f}', which is not one of its filters`)
        failures++
      }
    }
  }

  for (const f of Object.keys(jobs[job]?.filters ?? {})) {
    if (f !== 'all' && !used.has(f)) {
      console.log(`FAIL ${job}: filter '${f}' feeds no scan`)
      failures++
    }
  }
}

for (const job of Object.keys(jobs)) {
  if (Object.keys(jobs[job].scans).length && !(job in scans)) {
    console.log(`FAIL ${job}: has SCANS lines but no entry in scans here`)
    failures++
  }

  if (!(job in cases)) {
    console.log(`FAIL ${job}: has path filters but no cases here`)
    failures++
  }
}

if (failures) {
  console.log(`${failures} failure(s)`)
  process.exit(1)
}
