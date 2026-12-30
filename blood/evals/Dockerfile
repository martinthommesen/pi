# Build from the same Linux binaries in a temporary, allowlisted context.
FROM scratch AS without_docs
COPY runtime/ /
COPY --chmod=0111 pi-evals /app/pi-evals
USER 65532:65532
ENV HOME=/tmp/home PI_CODING_AGENT_DIR=/tmp/home/.pi/agent PATH=/app
WORKDIR /tmp
ENTRYPOINT ["/app/pi-evals", "worker"]

FROM without_docs AS with_docs
COPY docs/ /app/pi-docs/
