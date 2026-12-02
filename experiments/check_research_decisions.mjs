// Reuse stage 2.4.2's actual comparison/evidence checks; no browser or API writes.
import { readFileSync, writeFileSync } from 'node:fs'
import { comparisonIssues, strategyObservation } from '../frontend/src/services/algorithmBenchmark.ts'

const [input, output] = process.argv.slice(2)
if (!input || !output) throw new Error('Usage: node check_research_decisions.mjs audit-input.json observations.json')
const data = JSON.parse(readFileSync(input, 'utf8'))
const observations = data.map(entry => {
  const comparison = { ...entry.report, read_validation: entry.validation }
  return { comparison_id: comparison.id, family: entry.family, role: entry.role, seed: comparison.seed,
    issues: comparisonIssues(comparison), observation: strategyObservation(comparison) }
})
writeFileSync(output, JSON.stringify(observations, null, 2) + '\n', 'utf8')
