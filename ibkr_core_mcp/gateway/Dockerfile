FROM eclipse-temurin:21

WORKDIR /app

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

EXPOSE 5055

ENTRYPOINT ["/app/run_gateway.sh"]
