# Jugaad web (Next.js). Build from the repository root:
#   docker build -f infra/docker/web.Dockerfile \
#     --build-arg NEXT_PUBLIC_JUGAAD_API_URL=https://api.staging.example -t jugaad-web .
# NEXT_PUBLIC_* values are compiled into the client bundle: never put secrets there.
FROM node:22-trixie-slim AS build
RUN corepack enable
WORKDIR /repo
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml tsconfig.base.json ./
COPY apps/web/package.json apps/web/
COPY packages/contracts/package.json packages/contracts/
COPY packages/ui/package.json packages/ui/
RUN pnpm install --frozen-lockfile --filter @jugaad/web...
COPY apps/web apps/web
COPY packages/contracts packages/contracts
COPY packages/ui packages/ui
ARG NEXT_PUBLIC_JUGAAD_API_URL
ENV NEXT_PUBLIC_JUGAAD_API_URL=${NEXT_PUBLIC_JUGAAD_API_URL} NEXT_TELEMETRY_DISABLED=1
RUN pnpm --filter @jugaad/web build

FROM node:22-trixie-slim
RUN corepack enable
WORKDIR /repo
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1
COPY --from=build --chown=root:root /repo /repo
USER node
EXPOSE 3000
CMD ["pnpm", "--filter", "@jugaad/web", "start", "--hostname", "0.0.0.0", "--port", "3000"]
