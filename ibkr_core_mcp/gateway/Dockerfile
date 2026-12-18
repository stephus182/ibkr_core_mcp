FROM eclipse-temurin:21

WORKDIR /app

# Remove Canonical's service manager, which the base image brings and nothing here starts. Ubuntu
# builds its 26.04 image with Rockcraft and ships Pebble in it outside any system package ("For
# the time being, Pebble isn't delivered via a deb", https://bugs.launchpad.net/bugs/2153133), so
# the upgrade below cannot reach it, and the image scan reported it twice in a month for
# advisories in the Go release it was built with (2026-11-19, 2026-12-17; SECURITY.md, "Supply
# Chain — the libraries inside IBKR's zip"). `-f`: the build must not stop the day the base image
# no longer ships the file. Its bytes stay in the base layer; what is gone is the file in the
# container.
RUN rm -f /usr/bin/pebble && rm -rf /var/lib/pebble

# Upgrade the base image's own system packages first. The base image is rebuilt on its
# publisher's schedule, so an Ubuntu fix published since its last build reaches this image only
# here (CVE-2026-136270 in glibc, 2026-12-12; SECURITY.md, "Supply Chain — the libraries inside
# IBKR's zip"). `apt-get upgrade` never installs or removes a package (apt-get(8)); the
# DEBIAN_FRONTEND form is the one the base image's own Dockerfile uses for its install.
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get upgrade -y && apt-get install -y unzip curl && rm -rf /var/lib/apt/lists/*

# Download and unzip the official IBKR Client Portal Gateway
RUN mkdir api_gateway && cd api_gateway && \
    curl -O https://download2.interactivebrokers.com/portal/clientportal.gw.zip && \
    unzip clientportal.gw.zip && rm clientportal.gw.zip

RUN mkdir -p api_gateway/root

COPY conf.yaml api_gateway/root/conf.yaml
COPY run_gateway.sh /app/run_gateway.sh
COPY healthcheck.sh /usr/local/bin/healthcheck.sh
# There is no tickler in this image and there must not be one. tickler.sh stopped being
# copied on 2026-08-06 and was deleted from the tree on 2026-08-07; see run_gateway.sh
# for why renewal cannot live in the container.

RUN chmod +x /app/run_gateway.sh /usr/local/bin/healthcheck.sh

# The gateway runs as an account of its own, never as root (OWASP Docker Security Cheat Sheet,
# Rule #2; Docker's build best practices, USER: "Consider an explicit UID/GID"). uid and gid
# 10001: explicit, used by nothing in the base image, and not 1000, which is `ubuntu`'s. The
# account owns only what the gateway was measured writing (`docker diff`, 2026-12-12): IBKR's logs
# and Vert.x's file cache, under the working directory. The JVM also writes in /tmp, which the base
# image has at mode 1777. Everything else stays root's: the gateway reads it and cannot change it.
# Set here, not by `docker run -u`, which would also reach an image built before this line, whose
# files are root's. What it does not do: protect the session, which lives in the gateway process.
RUN groupadd -r -g 10001 ibkrgw \
    && useradd --no-log-init -r -u 10001 -g ibkrgw ibkrgw \
    && mkdir -p api_gateway/logs api_gateway/.vertx \
    && chown ibkrgw:ibkrgw api_gateway/logs api_gateway/.vertx

USER ibkrgw

EXPOSE 5055

ENTRYPOINT ["/app/run_gateway.sh"]
