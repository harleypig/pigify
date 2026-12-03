# The security scanners CI runs, pinned by tag and digest. Nothing builds
# this file: it is here so Dependabot's docker updates read each FROM line
# and propose a new scanner release as a pull request, and CI reads each
# image back by its stage name (the `image` script beside this file).
#
# Run directly, never as marketplace actions or vendor clouds. trivy: avoid
# aquasecurity/trivy-action and setup-trivy (compromised March 2026,
# CVE-2026-33634). semgrep: the OSS image with public registry rule packs,
# no Semgrep Cloud or token.
FROM aquasec/trivy:0.77.0@sha256:6c905f47039ccead7e05e9c452b9a880e02d5a410d7eb6b70fa71fd9f7f54a36 AS trivy
FROM semgrep/semgrep:1.164.0@sha256:207983631beecdbe7fa29196c7f4a7a5f29033933cdb76c687ce4a672e07618d AS semgrep
FROM ghcr.io/google/osv-scanner:v2.3.8@sha256:64e86bec6df2466feea5137fc7c78fb3b7c21ec077f014d7130f64810e50676b AS osv
FROM ghcr.io/zaproxy/zaproxy:stable@sha256:2ec1d5d5b44d55cfd02ba9b89cd26852f06d92b7fc0ce9f064b9463babc73074 AS zap
