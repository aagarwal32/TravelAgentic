// Runs every src/**/*.check.ts self-check (npm test). Each is a plain script that throws on
// a failed assertion, so this stops at the first failure with its output.
import { spawnSync } from 'node:child_process'
import { globSync } from 'node:fs'

const checks = globSync('src/**/*.check.ts').sort()
for (const file of checks) {
  const run = spawnSync(process.execPath, [file], { stdio: 'inherit' })
  if (run.status !== 0) {
    console.error(`\n${file} failed`)
    process.exit(run.status ?? 1)
  }
}
console.log(`\n${checks.length} checks passed`)
