# The whiteboard (Excalidraw, MIT), without the parts that need its maker's servers.
#
# Excalidraw publishes one image, "latest", and no numbered versions. The long number is the
# one of 2026-05-06. To take a newer one: docker buildx imagetools inspect
# excalidraw/excalidraw:latest, put its digest here, build, and draw something.
FROM excalidraw/excalidraw@sha256:f7ee194addd607bf831d2af0f0a34463dd4225e426cf35199ef0b12a803398e9 AS excalidraw

FROM nginx:1.30.9-alpine AS files
COPY --from=excalidraw /usr/share/nginx/html /app
COPY index.html start.js whiteboard.css sw.js prepare.sh /own/
RUN sh /own/prepare.sh /app /own

FROM nginx:1.30.9-alpine
COPY --from=files /app /usr/share/nginx/html
COPY nginx.conf /etc/nginx/conf.d/default.conf
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --retries=3 --start-period=10s \
    CMD wget -q --spider http://127.0.0.1:8080/ || exit 1
