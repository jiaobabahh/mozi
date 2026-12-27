FROM node:22-alpine AS builder

WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
# Keep the shared map tile guard at the same relative path as in the repository.
COPY backend/fulfillment/web/tile-guard.js backend/fulfillment/web/tile-guard.d.ts /app/backend/fulfillment/web/
# 天地图密钥必须在构建期注入：Vite 只把 VITE_ 前缀变量内联进产物，运行期改环境变量无效。
# 未提供时前端自动回退到 OpenStreetMap 底图（见 frontend/README.md 的底图说明）。
ARG VITE_TIANDITU_TOKEN=""
ENV VITE_TIANDITU_TOKEN=$VITE_TIANDITU_TOKEN
RUN npm run build

FROM nginx:alpine
COPY frontend/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=builder /app/frontend/dist /usr/share/nginx/html

EXPOSE 80
CMD ["nginx", "-g", "daemon off;"]
