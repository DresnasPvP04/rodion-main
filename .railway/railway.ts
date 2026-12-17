/**
 * The production environment on Railway. Nothing is deployed by this file alone: a person runs
 * `railway config plan`, reads the plan, then `railway config apply` (docs/RUNBOOK.md).
 *
 * Written against the `railway` package 3.23.1 and never applied yet. Read the first plan closely,
 * in particular the root directories, the references between services and the bucket variables.
 */
import {
  bucket,
  defineRailway,
  github,
  image,
  postgres,
  preserve,
  project,
  service,
  volume,
} from 'railway/iac'

const REPO = 'OWNER/fiscal-ai' // ← the GitHub repository
const BRANCH = 'main'

export default defineRailway(() => {
  const db = postgres('postgres')
  const files = bucket('files')

  // No domain: reachable on the private network only.
  const qdrant = service('qdrant', {
    source: image('qdrant/qdrant:v1.20.4'),
    volumeMounts: { '/qdrant/storage': volume('qdrant-data') },
    env: {
      QDRANT__SERVICE__HOST: '::', // IPv6 and IPv4
      QDRANT__SERVICE__API_KEY: { generator: '${{secret(48)}}' },
    },
  })

  const api = service('api', {
    source: github(REPO, { branch: BRANCH, rootDirectory: 'backend' }),
    build: { builder: 'DOCKERFILE', watchPatterns: ['backend/**'] },
    preDeploy: 'alembic upgrade head',
    healthcheck: '/health',
    healthcheckTimeout: 120,
    replicas: 1, // login throttling and the turn guard are in memory
    deploy: { restartPolicyType: 'ON_FAILURE', restartPolicyMaxRetries: 10 },
    env: {
      ENV: 'production',
      DATABASE_URL: db.env.DATABASE_URL,
      QDRANT_URL: 'http://${{qdrant.RAILWAY_PRIVATE_DOMAIN}}:6333',
      QDRANT_API_KEY: qdrant.env.QDRANT__SERVICE__API_KEY,
      LLM_PROVIDER: 'gemini',
      GEMINI_API_KEY: preserve(), // set in the dashboard, never here
      GEMINI_MODEL: 'gemini-3.8-flash',
      EMBEDDING_MODEL: 'gemini-embedding-2',
      EMBEDDING_DIMENSIONS: '1536',
      STORAGE_BACKEND: 's3',
      S3_ENDPOINT: '${{files.ENDPOINT}}',
      S3_BUCKET: '${{files.BUCKET}}',
      S3_REGION: '${{files.REGION}}',
      S3_ACCESS_KEY_ID: '${{files.ACCESS_KEY_ID}}',
      S3_SECRET_ACCESS_KEY: '${{files.SECRET_ACCESS_KEY}}',
      S3_ADDRESSING_STYLE: 'virtual',
      JWT_SECRET: { generator: '${{secret(64)}}' },
      CORS_ORIGINS: 'https://${{web.RAILWAY_PUBLIC_DOMAIN}}',
      REGISTRATION_MODE: 'invite',
      INVITE_CODE: { generator: '${{secret(20)}}' },
      // Railway's edge overwrites this header with the caller's address (docs/RUNBOOK.md has the
      // check to run after the first deployment).
      CLIENT_IP_HEADER: 'X-Real-IP',
      DAILY_MESSAGE_LIMIT: '100',
      // ALLOW_UNVERIFIED_RULES stays unset: calculations are refused until a person has verified
      // app/fiscal/rules/vat.yaml.
    },
  })

  const web = service('web', {
    source: github(REPO, { branch: BRANCH, rootDirectory: 'frontend' }),
    build: { builder: 'DOCKERFILE', watchPatterns: ['frontend/**'] },
    healthcheck: '/',
    // Read at build time (ARG in the Dockerfile): redeploy `web` if the API's address changes.
    env: { VITE_API_URL: 'https://${{api.RAILWAY_PUBLIC_DOMAIN}}' },
  })

  return project('fiscal-ai', { resources: [db, files, qdrant, api, web] })
})
