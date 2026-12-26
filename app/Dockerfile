# syntax=docker/dockerfile:1.6
#
# Next.js /inbox UI — production image.
#
# Mirrors what `./scripts/start.sh` runs as `pnpm dev` on the host, but
# built (`next build`) and served (`next start`) instead — same code, no
# HMR / Turbopack dev overhead. The relay it talks to lives in a sibling
# container; RELAY_URL is set in docker-compose.yml.

FROM node:20-bookworm-slim AS builder
WORKDIR /app

# Corepack lets us pin pnpm without a global install — matches the
# lockfileVersion 9.x produced by pnpm 9/10.
RUN corepack enable && corepack prepare pnpm@9 --activate

COPY package.json pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile

# Next bakes rewrite destinations into .next/routes-manifest.json at build
# time — if RELAY_URL isn't set here the manifest gets the localhost
# fallback baked in and every API call from the running container hits
# its own loopback (ECONNREFUSED). The runner stage's RELAY_URL is too
# late by then. docker-compose.yml passes `build.args.RELAY_URL`
# (http://openinflowwww-relay:8787). The default below is for a plain
# `docker build` beside a stack whose relay service is named `relay`.
ARG RELAY_URL=http://relay:8787
ENV RELAY_URL=$RELAY_URL
# The bio app behind /p/* (next.config.ts), baked in the same way.
ARG BIO_URL=http://openinflowwww-bio:8788
ENV BIO_URL=$BIO_URL
# The public site the app links back to (lib/site.ts). Empty = its default.
ARG NEXT_PUBLIC_SITE_URL=
ENV NEXT_PUBLIC_SITE_URL=$NEXT_PUBLIC_SITE_URL
# The product's name and logo (lib/brand.ts). Empty = Inflowwww and the OIF square.
ARG NEXT_PUBLIC_BRAND_NAME=
ENV NEXT_PUBLIC_BRAND_NAME=$NEXT_PUBLIC_BRAND_NAME
ARG NEXT_PUBLIC_BRAND_LOGO=
ENV NEXT_PUBLIC_BRAND_LOGO=$NEXT_PUBLIC_BRAND_LOGO
COPY . .
# A renamed deployment: the OF mirror's static pages (public/of-mirror, generated
# once for every deployment) name Inflowwww in their disabled controls' titles;
# rename them in the image, so every page, row copy and borrowed row says it.
RUN if [ -n "$NEXT_PUBLIC_BRAND_NAME" ]; then \
      grep -rlZ --include='*.html' Inflowwww public/of-mirror | xargs -0 -r node -e \
        'const fs = require("fs"); for (const f of process.argv.slice(1)) fs.writeFileSync(f, fs.readFileSync(f, "utf8").replaceAll("Inflowwww", process.env.NEXT_PUBLIC_BRAND_NAME))'; \
    fi
RUN NODE_OPTIONS=--max-old-space-size=4096 pnpm build

FROM node:20-bookworm-slim AS runner
WORKDIR /app

ENV NODE_ENV=production
ENV PORT=3001
ENV NODE_OPTIONS=--max-old-space-size=640

RUN corepack enable && corepack prepare pnpm@9 --activate

# Only what `next start` actually needs.
COPY --from=builder /app/node_modules ./node_modules
COPY --from=builder /app/.next ./.next
COPY --from=builder /app/public ./public
COPY --from=builder /app/package.json ./package.json
COPY --from=builder /app/next.config.ts ./next.config.ts
COPY --from=builder /app/lib/staticKeep.js /app/lib/brotliStatic.js ./lib/

EXPOSE 3001

# staticKeep adds the last builds' /_next/static files (volume at /app/static-keep), so a tab still on the
# build before a deploy loads its lazy chunks instead of reloading. No volume = this build's files only.
CMD ["sh", "-c", "node lib/staticKeep.js; exec pnpm start"]
