FROM node:22.14.0-bookworm-slim
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1
COPY package.json package-lock.json ./
COPY frontend/package.json ./frontend/package.json
RUN npm ci
COPY frontend ./frontend
RUN npm run build --workspace frontend
EXPOSE 3000
CMD ["npm", "run", "start", "--workspace", "frontend"]
