# Dev loop on the local k3d cluster: see infra/README.md#tilt-dev-loop.
#
# Builds the `dev` stages of the Dockerfiles, deploys them through the Helm chart
# with values-dev.yaml, and syncs source edits into the running containers
# instead of rebuilding.

# Tilt deploys to kubectl's current context, which a later `kubectl config
# use-context` may have moved off the local cluster.
if k8s_context() != 'k3d-squadopt':
    fail("kubectl's context is %s, not the local cluster: run `mise run cluster-up` first" % k8s_context())

# The images are pushed to the cluster's registry, which Tilt finds through the
# local-registry-hosting ConfigMap that k3d creates.

docker_build(
    'squadopt-backend',
    context='.',
    dockerfile='backend/Dockerfile',
    target='dev',
    only=['pyproject.toml', 'uv.lock', 'optimizer', 'backend'],
    live_update=[
        fall_back_on(['pyproject.toml', 'uv.lock', 'optimizer/pyproject.toml', 'backend/pyproject.toml']),
        sync('optimizer/src', '/app/optimizer/src'),
        sync('backend/src', '/app/backend/src'),
        # So that the migrate button applies a migration written since the build.
        sync('backend/alembic', '/app/backend/alembic'),
    ],
)

docker_build(
    'squadopt-frontend',
    context='frontend',
    target='dev',
    ignore=['e2e', 'playwright-report', 'test-results'],
    live_update=[
        fall_back_on(['frontend/package.json', 'frontend/bun.lock']),
        sync('frontend/src', '/app/src'),
    ],
)

k8s_yaml(helm(
    'infra/helm/squadopt',
    name='squadopt',
    namespace='squadopt',
    values=['infra/helm/squadopt/values-dev.yaml'],
))

k8s_yaml(blob('''
apiVersion: v1
kind: Namespace
metadata:
  name: squadopt
---
apiVersion: v1
kind: Secret
metadata:
  name: squadopt-jwt
  namespace: squadopt
stringData:
  JWT_SECRET: tilt-dev-only
'''))

k8s_resource(
    'squadopt-backend',
    new_name='backend',
    objects=['squadopt-jwt:secret'],
    labels=['backend'],
)
k8s_resource(
    'squadopt-frontend',
    new_name='frontend',
    objects=['squadopt:httproute'],
    links=[link('http://localhost:8080', 'app')],
    labels=['frontend'],
)
k8s_resource(
    new_name='postgresql',
    objects=['squadopt-postgresql:cluster'],
    labels=['db'],
)
# Runs on `tilt up` only. The Job uses the backend image, but has no running
# container to live update, so every backend edit would rebuild the image and
# migrate again.
k8s_resource(
    'squadopt-migrate-1',
    new_name='migrations',
    trigger_mode=TRIGGER_MODE_MANUAL,
    labels=['db'],
)

local_resource(
    'migrate',
    cmd='kubectl --context k3d-squadopt -n squadopt exec deploy/squadopt-backend -c backend -- alembic upgrade head',
    trigger_mode=TRIGGER_MODE_MANUAL,
    auto_init=False,
    labels=['db'],
)
