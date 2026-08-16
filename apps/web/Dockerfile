FROM node:22-alpine AS dependencies

WORKDIR /app
RUN corepack enable
COPY package.json pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile

FROM node:22-alpine AS builder

WORKDIR /app
RUN corepack enable
COPY --from=dependencies /app/node_modules ./node_modules
COPY . ./

# Next.js serializes next.config.ts into standalone/server.js. Build with a
# harmless marker; the runtime command replaces only that marker with the
# Compose-provided BACKEND_URL before starting the server.
ARG BACKEND_URL=http://knowledgeos-backend.invalid
ENV BACKEND_URL=${BACKEND_URL}
RUN pnpm build

FROM node:22-alpine AS runner

WORKDIR /app
ENV NODE_ENV=production \
    HOSTNAME=0.0.0.0 \
    PORT=3000

RUN addgroup --system --gid 1001 nodejs \
    && adduser --system --uid 1001 nextjs

COPY --from=builder --chown=nextjs:nodejs /app/public ./public
COPY --from=builder --chown=nextjs:nodejs /app/.next/standalone ./
COPY --from=builder --chown=nextjs:nodejs /app/.next/static ./.next/static
RUN chown -R nextjs:nodejs /app

USER nextjs
EXPOSE 3000

CMD ["sh", "-ec", "test -n \"${BACKEND_URL:-}\"; test \"${BACKEND_URL}\" != \"http://knowledgeos-backend.invalid\"; files=$(grep -rl 'http://knowledgeos-backend.invalid' . || true); if [ -n \"${files}\" ]; then printf '%s\\n' \"${files}\" | xargs sed -i \"s|http://knowledgeos-backend.invalid|${BACKEND_URL}|g\"; fi; exec node server.js"]
