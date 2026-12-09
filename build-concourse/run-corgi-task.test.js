require('ts-node/register')

const assert = require('node:assert/strict')
const test = require('node:test')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const { spawnSync } = require('node:child_process')
const { composeCorgiTaskScript, taskMaker, corgiTaskMaker } = require('./util.ts')
const { makePipeline } = require('./build-corgi.ts')

test.before(() => { process.env.CODE_VERSION = 'test-code-version' })

const wrapper = fs.readFileSync(path.join(__dirname, 'script/run_corgi_task.bash'), 'utf-8')
const realScript = (name) => fs.readFileSync(path.join(__dirname, 'script', name), 'utf-8')

// Concourse runs each task as `bash -cxe <script>`, so do the same here. stdio is ignored so that a straggling
// background process cannot hold the pipes open and make the test wait for it.
const runWrapper = ({ monitor, build, ids = {} }) => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'corgi-task-'))
    for (const [file, contents] of Object.entries(ids)) {
        fs.mkdirSync(path.dirname(path.join(dir, file)), { recursive: true })
        fs.writeFileSync(path.join(dir, file), contents)
    }
    const script = composeCorgiTaskScript(wrapper, monitor, build)
    const started = Date.now()
    const result = spawnSync('bash', ['-cxe', script], {
        cwd: dir,
        stdio: 'ignore',
        env: { PATH: process.env.PATH, IO_BOOK: 'book', INPUT_SOURCE_DIR: 'input-source' }
    })
    return { status: result.status, seconds: (Date.now() - started) / 1000, dir }
}
const withId = { 'book/job_id': '42' }

test('returns the build status and stops the monitor when the build finishes first', () => {
    const ok = runWrapper({ monitor: 'sleep 30', build: 'exit 0', ids: withId })
    assert.equal(ok.status, 0)
    assert.ok(ok.seconds < 10, `took ${ok.seconds}s`)

    const failed = runWrapper({ monitor: 'sleep 30', build: 'exit 7', ids: withId })
    assert.equal(failed.status, 7)
})

test('fails the task when the monitor exits nonzero while the build is running', () => {
    const result = runWrapper({ monitor: 'sleep 0.2; exit 1', build: 'sleep 5; exit 0', ids: withId })
    assert.equal(result.status, 1)
    assert.ok(result.seconds < 4, `took ${result.seconds}s`)
})

const isAlive = (pid) => { try { process.kill(pid, 0); return true } catch { return false } }
const waitUntilDead = (pid, seconds = 3) => {
    for (let i = 0; i < seconds * 10 && isAlive(pid); i++) spawnSync('sleep', ['0.1'])
    return !isAlive(pid)
}
const readPid = (dir, file) => parseInt(fs.readFileSync(path.join(dir, file), 'utf-8'), 10)

test('stops everything the build started, not just its subshell, when the monitor fails the task', () => {
    const result = runWrapper({
        monitor: 'sleep 0.5; exit 1',
        build: 'sleep 30 & echo $! > build_child_pid; wait',
        ids: withId
    })
    assert.equal(result.status, 1)
    assert.ok(waitUntilDead(readPid(result.dir, 'build_child_pid')), 'the build child is still running')
})

test('kills build processes that ignore TERM after a short grace period', () => {
    const result = runWrapper({
        monitor: 'sleep 0.5; exit 1',
        build: 'trap "" TERM; sleep 30 & echo $! > build_child_pid; wait',
        ids: withId
    })
    assert.equal(result.status, 1)
    assert.ok(result.seconds < 8, `took ${result.seconds}s`)
    assert.ok(waitUntilDead(readPid(result.dir, 'build_child_pid')), 'the build child is still running')
})

test('stops everything the monitor started when the build finishes first', () => {
    const result = runWrapper({
        monitor: 'sleep 30 & echo $! > monitor_child_pid; wait',
        build: 'sleep 0.5; exit 0',
        ids: withId
    })
    assert.equal(result.status, 0)
    assert.ok(waitUntilDead(readPid(result.dir, 'monitor_child_pid')), 'the monitor child is still running')
})

test('keeps waiting for the build when the monitor exits cleanly first', () => {
    const ok = runWrapper({ monitor: 'exit 0', build: 'sleep 1; exit 0', ids: withId })
    assert.equal(ok.status, 0)
    assert.ok(ok.seconds >= 1, `returned after ${ok.seconds}s, before the build finished`)

    const failed = runWrapper({ monitor: 'exit 0', build: 'sleep 1; exit 5', ids: withId })
    assert.equal(failed.status, 5)
})

test('fails the task when the monitor exits nonzero before the wrapper starts waiting', () => {
    const result = runWrapper({ monitor: 'exit 1', build: 'sleep 5; exit 0', ids: withId })
    assert.equal(result.status, 1)
    assert.ok(result.seconds < 4, `took ${result.seconds}s`)
})

const lineCount = (dir, file) => fs.readFileSync(path.join(dir, file), 'utf-8').trim().split('\n').length
// `sh -c 'kill -9 $PPID'` SIGKILLs the monitor subshell (bash 3.2, as on macOS, has no $BASHPID)
const killMonitor = `sh -c 'kill -9 $PPID'`

test('restarts a monitor that is killed by a signal', () => {
    const result = runWrapper({
        monitor: `echo started >> monitor_starts; [ -f killed ] || { touch killed; ${killMonitor}; }; sleep 30`,
        build: 'sleep 3; exit 0',
        ids: withId
    })
    assert.equal(result.status, 0)
    assert.equal(lineCount(result.dir, 'monitor_starts'), 2)
})

test('fails the task and stops the build once a monitor killed by a signal has been restarted 3 times', () => {
    const result = runWrapper({
        monitor: `echo started >> monitor_starts; ${killMonitor}`,
        build: 'sleep 30 & echo $! > build_child_pid; wait',
        ids: withId
    })
    assert.equal(result.status, 1)
    assert.equal(lineCount(result.dir, 'monitor_starts'), 4)
    assert.ok(result.seconds < 15, `took ${result.seconds}s`)
    assert.ok(waitUntilDead(readPid(result.dir, 'build_child_pid')), 'the build child is still running')
})

test('is a fatal error when the job id cannot be found', () => {
    const result = runWrapper({ monitor: 'exit 0', build: 'exit 0' })
    assert.equal(result.status, 1)
})

test('finds the job id in IO_BOOK or INPUT_SOURCE_DIR and gives it to the monitor', () => {
    const monitor = 'echo "$CORGI_JOB_ID" > seen_job_id'
    const fromBook = runWrapper({ monitor, build: 'sleep 1', ids: { 'book/job_id': '42' } })
    assert.equal(fs.readFileSync(path.join(fromBook.dir, 'seen_job_id'), 'utf-8').trim(), '42')

    const fromInput = runWrapper({ monitor, build: 'sleep 1', ids: { 'input-source/id': '7' } })
    assert.equal(fs.readFileSync(path.join(fromInput.dir, 'seen_job_id'), 'utf-8').trim(), '7')
})

test('the real wrapper, monitor and build scripts compose into valid bash', () => {
    const script = composeCorgiTaskScript(wrapper, realScript('task_status_check.sh'), realScript('run_task.bash'))
    const result = spawnSync('bash', ['-n'], { input: script, encoding: 'utf-8' })
    assert.equal(result.status, 0, result.stderr)
})

// task_status_check.sh against a stub curl that serves one response per request: a JSON body with HTTP 200, or
// NO_RESPONSE for a request that gets none (HTTP 000, as curl reports a timeout). sleep is stubbed out.
const hasJq = spawnSync('jq', ['--version']).status === 0
const runMonitor = (responses) => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'corgi-monitor-'))
    const bin = path.join(dir, 'bin')
    fs.mkdirSync(bin)
    fs.writeFileSync(path.join(dir, 'responses'), responses.join('\n') + '\n')
    fs.writeFileSync(path.join(bin, 'curl'), [
        '#!/usr/bin/env bash',
        `n=$(cat "${dir}/requests" 2>/dev/null || echo 0); echo $((n + 1)) > "${dir}/requests"`,
        `body=$(sed -n "$((n + 1))p" "${dir}/responses")`,
        'while [[ $# -gt 0 ]]; do [[ $1 == -o ]] && out=$2; shift; done',
        'if [[ $body == NO_RESPONSE ]]; then printf 000; exit 28; fi',
        'printf "%s" "$body" > "$out"; printf 200'
    ].join('\n'), { mode: 0o755 })
    fs.writeFileSync(path.join(bin, 'sleep'), '#!/bin/sh\n', { mode: 0o755 })
    const result = spawnSync('bash', ['-cxe', realScript('task_status_check.sh')], {
        encoding: 'utf-8',
        timeout: 10000,
        env: {
            PATH: `${bin}:${process.env.PATH}`,
            CORGI_JOB_ID: '42',
            CORGI_API_URL: 'http://corgi.invalid',
            PROCESSING_STATES: '@(1|2)',
            COMPLETED_STATES: '@(5)',
            ABORTED_STATES: '@(4)'
        }
    })
    return { status: result.status, stdout: result.stdout }
}
const processing = '{"status":{"id":"2"}}'
const completed = '{"status":{"id":"5"}}'

test('monitor: tolerates up to 2 failed requests in a row, counting from the last good response', { skip: !hasJq }, () => {
    const result = runMonitor(['<html>', 'NO_RESPONSE', processing, '{"status":{}}', '{"x"', completed])
    assert.equal(result.status, 0, result.stdout)
    assert.match(result.stdout, /HTTP '200'\), retrying \(1\/3\)/)
    assert.match(result.stdout, /HTTP '000'\), retrying \(2\/3\)/)
    assert.doesNotMatch(result.stdout, /torpedoing/)
})

test('monitor: torpedoes the build after 3 failed requests in a row, including unreadable responses', { skip: !hasJq }, () => {
    for (const bad of [['<html>', '{"x"', 'garbage'], ['{}', '{"status":{}}', '{"status":{"id":null}}'], ['NO_RESPONSE', '<html>', 'NO_RESPONSE']]) {
        const result = runMonitor(bad)
        assert.equal(result.status, 1, result.stdout)
        assert.match(result.stdout, /Unable to get the job status .*, torpedoing the build/)
    }
})

test('monitor: torpedoes the build on the first aborted or unknown status', { skip: !hasJq }, () => {
    const aborted = runMonitor(['{"status":{"id":"4"}}'])
    assert.equal(aborted.status, 1)
    assert.match(aborted.stdout, /Job aborted via UI/)

    const unknown = runMonitor(['{"status":{"id":"9"}}'])
    assert.equal(unknown.status, 1)
    assert.match(unknown.stdout, /Unknown job status id \('9'\)/)
})

const stagingEnv = () => ({ ...require('./env/corgi-staging.json'), CODE_VERSION: 'test-code-version' })
const allTasks = (pipeline) => pipeline.jobs.flatMap(job => collectTasks(job.plan))
const collectTasks = (node) => {
    if (Array.isArray(node)) return node.flatMap(collectTasks)
    if (node && typeof node === 'object') return [...(node.task ? [node] : []), ...Object.values(node).flatMap(collectTasks)]
    return []
}
const scriptOf = (task) => task.config.run.args[1]

test('every Corgi task runs through the wrapper, and no separate status-check task remains', () => {
    const tasks = allTasks(makePipeline(stagingEnv()))
    assert.ok(tasks.length > 0)
    assert.equal(tasks.some(task => task.task === 'status-check'), false)
    for (const task of tasks) {
        assert.match(scriptOf(task), /CORGI_JOB_ID/, `${task.task} is missing the monitor`)
        assert.ok(task.config.params.CORGI_API_URL, `${task.task} is missing CORGI_API_URL`)
        assert.ok(task.config.params.ABORTED_STATES, `${task.task} is missing the status lists`)
        assert.equal(spawnSync('bash', ['-n'], { input: scriptOf(task) }).status, 0, `${task.task} is not valid bash`)
    }
})

test('SKIP_TORPEDO_TASK runs Corgi tasks without the monitor', () => {
    const tasks = allTasks(makePipeline({ ...stagingEnv(), SKIP_TORPEDO_TASK: '1' }))
    for (const task of tasks) {
        assert.doesNotMatch(scriptOf(task), /CORGI_JOB_ID/)
        assert.equal(task.config.params.ABORTED_STATES, undefined)
    }
})

test('taskMaker without the opt-in (the webhosting case) is plain run_task.bash with no monitor env', () => {
    const step = { name: 'some-step', inputs: ['book'], outputs: [], env: {} }
    const env = stagingEnv()
    const task = taskMaker(env, step)
    assert.doesNotMatch(scriptOf(task), /CORGI_JOB_ID/)
    assert.equal(task.config.params.CORGI_API_URL, undefined)
    assert.equal(task.config.params.ABORTED_STATES, undefined)
    assert.match(scriptOf(corgiTaskMaker(env, step)), /CORGI_JOB_ID/)
})
