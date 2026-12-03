import * as fs from 'fs'
import * as path from 'path'
import { Step } from './step-definitions'

const buildLogRetentionDays = 14
const genericErrorMessage = 'Error occurred in Concourse. See logs for details.'
const genericAbortMessage = 'Job was aborted.'

export enum JobType {
    PDF = 1,
    DIST_PREVIEW = 2,
    GIT_PDF = 3,
    GIT_DIST_PREVIEW = 4,
    GIT_DOCX = 5,
    GIT_EPUB = 6,
    GIT_PPTX = 7
}
export enum Status {
    QUEUED = 1,
    ASSIGNED = 2,
    PROCESSING = 3,
    FAILED = 4,
    SUCCEEDED = 5,
    ABORTED = 6
}


// A Boolean value denotes that the value will be looked up from this scripts' environment and `true` indicates that it is required
export type Env = { [key: string]: string | boolean }
export type DockerDetails = {
    repository: string
    tag: string
    username?: string
    password?: string
    corgiApiUrl?: string
}

export type Pipeline = any
export type ConcourseTask = {
    task: string
    config: {
        platform: 'linux'
        image_resource: {
            type: 'docker-image'
            source: {
                insecure_registries?: string[]
                
                repository: string
                tag: string
                username?: string
                password?: string
            }
        },
        params: Env
        run: { path: string,
            args: string[]}
        inputs: Array<{name: string}>
        outputs: Array<{name: string}>
    }
} | {
    get: string
    trigger: boolean
    version: 'every'
}

export enum RESOURCES {
    S3_GIT_QUEUE = 's3-git-queue',
    TICKER = 'ticker',
    CORGI_GIT_PDF = 'corgi-git-pdf',
    CORGI_GIT_WEB = 'corgi-git-dist-preview',
    CORGI_GIT_DOCX = 'corgi-git-docx',
    CORGI_GIT_EPUB = 'corgi-git-epub',
    CORGI_GIT_PPTX = 'corgi-git-pptx',
    SLACK_CE_STREAM = 'slack-notifier-ce-stream'
}
export enum RESOURCE_TYPES {
    SLACK_NOTIFY = 'slack-notifier'
}
// Note: toConcourseTask converts these into IO_BOOK-style environment variables for the tasks to use
// so that the scripts do not have to hardcode these directories into the script file
export enum IO {
    BOOK = 'book',
    COMMON_LOG = 'common-log',

    // Git directories
    FETCHED = 'fetched', // 'fetched-book-group'
    FETCH_META = 'fetch-meta',
    INITIAL_RESOURCES = 'initial-resources',
    RESOURCES = 'resources',
    ASSEMBLED = 'assembled', // 'assembled-book-group',
    ASSEMBLE_META = 'assemble-meta', // 'assembled-metadata-group',
    BAKED = 'baked', // 'baked-book-group',
    BAKE_META = 'bake-meta', // 'baked-metadata-group',
    LINKED = 'linked', // 'linked-single',
    ARTIFACTS = 'artifacts', // 'artifacts-single',
    DISASSEMBLE_LINKED = 'disassemble-linked', // 'disassembled-linked-single',
    JSONIFIED = 'jsonified', // 'jsonified-single',
    EPUB = 'epub',
    DOCX = 'docx', // 'docx-single'
    PPTX = 'pptx',
    SUPER = 'super',
    ANCILLARY = 'ancillary',
}

export type TaskNode = {
    inputs: IO[]
    outputs: IO[]
    staticEnv: Env
    dynamicEnvKeys: string[]
    name: string
    code: string
}

export const expect = <T>(v: T | null | undefined, message: string = 'BUG/ERROR: This value is expected to exist'): T => {
    /* istanbul ignore if */
    if (v == null) {
        throw new Error(message)
    }
    return v
}
const bashy = (cmd: string) => ({
    path: '/bin/bash',
    args: ['-cxe', cmd]
})
export const populateEnv = (env: KeyValue, envKeys: Env) => {
    const ret: any = {}
    for (const key in envKeys) {
        const value = envKeys[key]
        if (value === true) {
            ret[key] = expect(env[key], `Expected environment variable '${key}' to be set but it was not.`)
        } else 
        /* istanbul ignore else */
        if (value === false) {
            ret[key] = env[key]
        } else if(typeof value === 'string') {
            ret[key] = value
        } else {
            throw new Error('BUG: Unsupported type')
        }
    }
    return ret
}
const toUpperCamel = (s: string) => s.toUpperCase().replace(/-/g, '_')
const ioToEnvVars = (inputs: string[], outputs: string[]) => {
    const ret = {}
    inputs.forEach(s => ret[`IO_${toUpperCamel(s)}`] = s)
    outputs.forEach(s => ret[`IO_${toUpperCamel(s)}`] = s)
    return ret
}
function toDockerTag(codeVersion: string) {
    /* istanbul ignore next */
    return codeVersion.startsWith(RANDOM_DEV_CODEVERSION_PREFIX) ? 'main' : codeVersion
}
export function toDockerSourceSection(env: KeyValue) {
    /* istanbul ignore next */
    return {
        insecure_registries: env.DOCKER_REGISTRY_HOST ? [env.DOCKER_REGISTRY_HOST] : undefined,
        repository: env.DOCKER_REGISTRY_HOST ? `${env.DOCKER_REGISTRY_HOST}/${expect(env.DOCKER_REPOSITORY)}` : expect(env.DOCKER_REPOSITORY),
        tag: toDockerTag(expect(env.CODE_VERSION))
    }
}
export const toConcourseTask = (env: KeyValue, taskName: string, inputs: string[], outputs: string[], envNames: Env, cmd: string): ConcourseTask => ({
    task: taskName,
    config: {
        platform: 'linux',
        image_resource: {
            type: 'docker-image',
            source: toDockerSourceSection(env)
        },
        params: {...ioToEnvVars(inputs, outputs), ...populateEnv(env, envNames)},
        run: bashy(cmd),
        inputs: inputs.map(name => ({ name })),
        outputs: outputs.map(name => ({ name })),
    }
})
export const readScript = (pathToFile: string) => `${fs.readFileSync(path.resolve(__dirname, pathToFile), { encoding: 'utf-8' })}\n# Source: ${pathToFile}`

export const reportToCorgi = (resource: RESOURCES) => {
    return (status: number, extras?: any) => {
        return {
            put: resource,
            params: {
                id: `${resource}/id`,
                status_id: status,
                ...extras
            }
        }
    }
}

export type SlackNotifyOptions = {
    alert_type?: 'default' | 'success' | 'failed' | 'started' | 'aborted'
    channel?: string
    message?: string
    text?: string
    color?: string
}

export const reportToSlack = (resource: RESOURCES) => {
    return (params: SlackNotifyOptions) => {
        return { put: resource, params }
    }
}

const toBashCaseMatch = (list: Status[]) => `@(${list.join('|')})`

// Environment for the Corgi status monitor (script/task_status_check.sh), which run_corgi_task.bash runs alongside the build
const corgiMonitorEnv: Env = {
    CORGI_API_URL: true,
    PROCESSING_STATES: toBashCaseMatch([Status.QUEUED, Status.ASSIGNED, Status.PROCESSING]),
    COMPLETED_STATES: toBashCaseMatch([Status.FAILED, Status.SUCCEEDED]),
    ABORTED_STATES: toBashCaseMatch([Status.ABORTED])
}

const MONITOR_MARKER = '#<<MONITOR_SCRIPT>>'
const BUILD_MARKER = '#<<BUILD_SCRIPT>>'

// Concourse runs each task as one inline script (see toConcourseTask), so run_corgi_task.bash cannot call the other
// scripts by path. Instead each of its marker lines is replaced by the text of that script.
export const composeCorgiTaskScript = (wrapper: string, monitor: string, build: string) => {
    for (const marker of [MONITOR_MARKER, BUILD_MARKER]) {
        /* istanbul ignore if */
        if (wrapper.split(marker).length !== 2) {
            throw new Error(`BUG: expected exactly one '${marker}' line in the Corgi task wrapper`)
        }
    }
    // Replacer functions so that '$' in the scripts is not treated as a replacement pattern
    return wrapper.replace(MONITOR_MARKER, () => monitor).replace(BUILD_MARKER, () => build)
}
const readCorgiTaskScript = () => composeCorgiTaskScript(
    readScript('script/run_corgi_task.bash'),
    readScript('script/task_status_check.sh'),
    readScript('script/run_task.bash')
)

export const wrapGenericCorgiJob = (env: KeyValue, jobName: string, resource: RESOURCES, step: Pipeline, extraArgs?: any) => {
    const report = reportToCorgi(resource)
    return {
        name: jobName,
        build_log_retention: {
            days: buildLogRetentionDays
        },
        plan: [
            {
                do: [
                    { get: resource, trigger: true, version: 'every' }
                ],
                on_failure: report(Status.FAILED, {
                    error_message: genericErrorMessage
                })
            },
            step
        ],
        on_error: report(Status.FAILED, {
            error_message: genericErrorMessage
        }),
        on_abort: report(Status.ABORTED, {
            error_message: genericAbortMessage
        }),
        ...extraArgs
    }
}

// Corgi tasks run through run_corgi_task.bash so that the status monitor shares the task's container. Other pipelines
// (webhosting) get run_task.bash only, because they have no Corgi job to monitor.
export const taskMaker = (env: KeyValue, step: Step, monitorCorgiStatus = false) => toConcourseTask(
    env,
    step.name,
    step.inputs,
    [...step.outputs, IO.COMMON_LOG],
    { TASK_NAME: step.name, CODE_VERSION: true, ...(monitorCorgiStatus ? corgiMonitorEnv : {}), ...step.env },
    monitorCorgiStatus ? readCorgiTaskScript() : readScript('script/run_task.bash')
)
// SKIP_TORPEDO_TASK is used by the local pipeline to run without the status monitor
export const corgiTaskMaker = (env: KeyValue, step: Step) => taskMaker(env, step, !env.SKIP_TORPEDO_TASK)

const rand = (len: number) => Math.random().toString().substr(2, len)
export const randId = rand(7)
export const RANDOM_DEV_CODEVERSION_PREFIX = 'random-dev-codeversion'

function defaultEnv(env: KeyValue, key: string, optional?: boolean) {
    const v = process.env[key] || env[key]
    /* istanbul ignore if */
    if (!v && !optional) {
        throw new Error(`ERROR: Missing environment variable: ${key}`)
    }
    env[key] = v
}
export function loadEnv(pathToJson: string) {
    const env: KeyValue = require(pathToJson)
    /* istanbul ignore if */
    if (!env.AWS_ACCESS_KEY_ID) {
        // Don't pull the session token from environment if we are loading AWS 
        // keys from the JSON file (anything but local)
        defaultEnv(env, 'AWS_SESSION_TOKEN', true)
    }
    // Prefer environment vars over the JSON files
    for (const key of Object.keys(env)) {
        if (process.env[key]) {
            env[key] = process.env[key]
        }
    }
    defaultEnv(env, 'CODE_VERSION')
    defaultEnv(env, 'AWS_ACCESS_KEY_ID')
    defaultEnv(env, 'AWS_SECRET_ACCESS_KEY')
    defaultEnv(env, 'ANCILLARIES_HOST')
    defaultEnv(env, 'ANCILLARY_TYPE_CONFIG')
    defaultEnv(env, 'DOCKER_REPOSITORY', true)
    defaultEnv(env, 'DOCKER_REGISTRY_HOST', true)
    defaultEnv(env, 'GDOC_GOOGLE_FOLDER_ID', true)
    defaultEnv(env, 'GOOGLE_SERVICE_ACCOUNT_CREDENTIALS', true)

    return env
}

export function stepsToTasks(env: KeyValue, steps: Step[]): ConcourseTask[] {
    return steps.map(step => taskMaker(env, step))
}
export function corgiStepsToTasks(env: KeyValue, steps: Step[]): ConcourseTask[] {
    return steps.map(step => corgiTaskMaker(env, step))
}

export type KeyValue = {
    CODE_VERSION: string

    DOCKER_REPOSITORY: string
    DOCKER_REGISTRY_HOST: string
    CORGI_API_URL: string
    CORGI_CLOUDFRONT_URL: string
    CORGI_ARTIFACTS_S3_BUCKET: string

    MAX_INFLIGHT_JOBS: number
    WEB_QUEUE_STATE_S3_BUCKET: string

    PIPELINE_TICK_INTERVAL: string // '12h'
    REX_PROD_PREVIEW_URL: string
    REX_PREVIEW_URL: string

    // Used just for the local concourse file. Used for skipping the the torpedo-task
    // that stops the job when the user cancels or the job is complete
    SKIP_TORPEDO_TASK: string

    // Secrets
    GH_SECRET_CREDS?: string
    AWS_ACCESS_KEY_ID: string
    AWS_SECRET_ACCESS_KEY: string
    AWS_SESSION_TOKEN?: string
    QUEUE_SUFFIX: string
    STATE_PREFIX: string
    SLACK_WEBHOOK_CE_STREAM: string
    SLACK_WEBHOOK_UNIFIED: string
}