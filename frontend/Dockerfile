ARG DAI_FRONTEND_NODE_BASE_IMAGE=node:20-alpine
ARG DAI_FRONTEND_NGINX_BASE_IMAGE=nginx:alpine

FROM ${DAI_FRONTEND_NODE_BASE_IMAGE} AS builder
WORKDIR /app
COPY package*.json ./
RUN npm ci
COPY . .
RUN npm run build

FROM ${DAI_FRONTEND_NGINX_BASE_IMAGE}
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY nginx.conf.template /etc/nginx/templates/dai-default.conf.template
COPY docker-entrypoint.d/30-dai-gateway.sh /docker-entrypoint.d/30-dai-gateway.sh
RUN chmod 755 /docker-entrypoint.d/30-dai-gateway.sh
COPY --from=builder /app/dist /usr/share/nginx/html
EXPOSE 80
CMD ["nginx", "-g", "daemon off;"]
