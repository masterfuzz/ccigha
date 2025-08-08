from gha import *
from e2ejobs import e2e_job_args

GCP_INTERNAL_CONTAINERS_PROJECT_ID = secret("GCP_INTERNAL_CONTAINERS_PROJECT_ID")
GCP_INTERNAL_CONTAINERS_SERVICE_ACCOUNT_KEY = secret(
    "GCP_INTERNAL_CONTAINERS_SERVICE_ACCOUNT_KEY"
)
TETRATE_CI_SSH_PRIVATE_KEY = secret("TETRATE_CI_SSH_PRIVATE_KEY")
GCR_READONLY_JSON = secret("GCR_READONLY_JSON")

INTERNAL_HUB = "gcr.io/tetrate-internal-containers"
checkout = uses("actions/checkout@v3")
checkout_depth_0 = uses("actions/checkout@v3", **{"fetch-depth": "0"})


def setup_go(go_version="1.20.5"):
    return uses("actions/setup-go@v4", **{"go-version": go_version})


def configure_ssh(ssh_private_key=None):
    return uses(
        "./.github/actions/configure-ssh",
        **{"ssh-private-key": ssh_private_key or TETRATE_CI_SSH_PRIVATE_KEY},
    )


@action
def setup_readonly_gcr(gcr_json):
    """Install gcloud cli and log into GCR with readonly token

    gcr_json: The GCP JSON key text (not file path)"""
    return [
        uses("google-github-actions/auth@v1", credentials_json=gcr_json),
        uses("google-github-actions/setup-gcloud@v1"),
        run("gcloud auth configure-docker"),
    ]


@action
def setup_gcloud_auth(project_id, service_account_key):
    """Setup gcloud and docker login to GCR

    project_id: GCP project ID
    service_account_key: Service account key
    """
    return [
        uses(
            "google-github-actions/setup-gcloud@v0",
            version="latest",
            project_id=project_id,
        ),
        uses(
            "google-github-actions/auth@v1",
            _id="gcloud_auth",
            credentials_json=service_account_key,
            create_credentials_file="true",
        ),
        run(
            'echo "::set-output name=key::$(cat ${{ steps.gcloud_auth.outputs.credentials_file_path }})"',
            _id="key",
        ),
        uses(
            "docker/login-action@v2",
            registry="gcr.io",
            username="_json_key",
            password="${{ steps.key.outputs.key }}",
        ),
    ]


def build_project(project: str, needs=None) -> Job:
    return Job(
        f"build-{project.replace('/','-')}",
        env={
            "DOCKER_BUILDKIT": "1",
            "PLATFORMS": "linux/amd64,linux/arm64",
            "INTERNAL_HUB": INTERNAL_HUB,
        },
        steps=[
            checkout,
            configure_ssh(),
            setup_go(),
            setup_gcloud_auth(
                GCP_INTERNAL_CONTAINERS_PROJECT_ID,
                GCP_INTERNAL_CONTAINERS_SERVICE_ACCOUNT_KEY,
            ),
            run("mkdir -p ./workspace"),
            uses("docker/setup-qemu-action@v1"),
            uses("docker/setup-buildx-action@v1"),
            run(f"make docker-push -C {project}"),
        ],
        needs=needs if needs else ["vendor"],
    )


def build_package(name: str, project: str, needs=None) -> Job:
    return Job(
        name,
        steps=[
            checkout,
            setup_go(),
            setup_gcloud_auth(
                GCP_INTERNAL_CONTAINERS_PROJECT_ID,
                GCP_INTERNAL_CONTAINERS_SERVICE_ACCOUNT_KEY,
            ),
            uses("docker/setup-qemu-action@v1"),
            uses("docker/setup-buildx-action@v1"),
            run(f"make docker-push -C {project}"),
            run(f"make packages -C {project}"),
            run(f"make upload-packages -C {project}"),
            run(f"make test-packages -C {project} -j 5"),
            run(f"make test-packages-nonfree -C {project} -j 5"),
        ],
        needs=needs or ["vendor"],
    )


def sync_registries(crane_version="v0.12.0") -> Job:
    return Job(
        "sync-registries",
        steps=[
            checkout,
        ],
    )


def junit_report(report_paths, fail_on_failure, check_name):
    return uses(
        "mikepenz/action-junit-report@v3",
        report_paths=report_paths,
        fail_on_failure=str(fail_on_failure),
        check_name=check_name,
    )


def upload_artifact(path, name=None):
    if name:
        return uses("actions/upload-artifact@v3", name=name, path=path)
    return uses("actions/upload-artifact@v3", path=path)


@action
def e2e_test_action(
    ssh_key, gcr_json, go_version, test_suite, kind_version, k8s_version, single_test=""
):
    """Runs an e2e suite

    ssh_key: SSH private key
    gcr_json: GCP JSON service account key
    go_version: Go version used
    test_suite: The TSB test suite to run
    kind_version: The version of KinD to use for the tests
    k8s_version: The kubernetes version to use
    single_test: The test to run within the suite
    """
    return [
        configure_ssh(ssh_key),
        setup_go(go_version),
        setup_readonly_gcr(gcr_json),
        uses("docker/setup-qemu-action@v1"),
        uses("docker/setup-buildx-action@v1"),
        run(f"scripts/ci/pre-vm.sh kind-{kind_version} k8s-{k8s_version}"),
        run("make kind-cluster -C test/e2e/tcc"),
        run("make pull.tctl -C test/e2e/tcc"),
        run(
            "make -C test e2e BUILD_TCTL_BINARY=false | tee /tmp/go-e2e.out",
            env=dict(TSB_TEST_SUITE=test_suite, SINGLE_TEST=single_test),
        ),
        run(
            """
        go install github.com/jstemmer/go-junit-report@v0.9.1
        mkdir -p /tmp/test-results/e2e
        go-junit-report < /tmp/go-e2e.out > /tmp/test-results/e2e/results.xml
        """
        ),
        junit_report("/tmp/test-results/e2e/results.xml", "true", f"e2e {test_suite}"),
        upload_artifact(
            "/tmp/test-results/e2e/results.xml", f"e2e {test_suite} test results"
        ),
        upload_artifact(
            "test/e2e/web-ui/cypress/test-results", "web-ui cypress test resutls"
        ),
        run(
            """
        mkdir -p test/e2e/tcc/build/kind/logs
        mkdir -p test/e2e/artifacts
        kind export logs test/e2e/tcc/build/kind/logs
        tar -cvzf test/e2e/artifacts/kind-logs.tgz -C test/e2e/tcc/build/kind/logs .
        tar -cvzf test/e2e/artifacts/test-workdir.tgz -C test/e2e/tcc/build/test-workdir .
        set +o pipefail # to turn off default CircleCI behaviour (/bin/bash -eo pipefail) that would cause pipeline below to fail when grep finds no matches
        ls -1 test/e2e/web-ui/cypress | grep -F -e videos -e screenshots -e test-results | xargs --no-run-if-empty tar -cvzf test/e2e/artifacts/web-ui-cypress.tgz -C test/e2e/web-ui/cypress
        tar czf artifacts.tgz test/e2e/artifacts
        """
        ),
        upload_artifact("artifacts.tgz", f"e2e {test_suite} artifacts"),
    ]


def e2e(
    name,
    suite="organization",
    single_test="",
    k8s="v1.20.15",
    enable_istio_isolation_boundaries=False,
    gitops_enabled=False,
    istio_cni_enabled=False,
    fetch_cypress_in_background=False,
    needs=None,
) -> Job:
    return Job(
        name,
        env=dict(
            K8S_VERSION=k8s,
            TSB_TEST_SUITE=suite,
            HUB=INTERNAL_HUB,
            TSB_E2E_TCTL_DEBUG_MODE="true",
            SINGLE_TEST=single_test,
            TSB_E2E_ENABLE_ISTIO_ISOLATION_BOUNDARIES=enable_istio_isolation_boundaries,
            TSB_E2E_GITOPS_ENABLED=gitops_enabled,
            TSB_E2E_ISTIO_CNI_ENABLED=istio_cni_enabled,
        ),
        steps=[
            checkout,
            setup_go(),
            run(f"scripts/ci/pre-vm.sh kind-v0.11.1 k8s-{k8s}"),
            setup_gcloud_auth(
                GCP_INTERNAL_CONTAINERS_PROJECT_ID,
                GCP_INTERNAL_CONTAINERS_SERVICE_ACCOUNT_KEY,
            ),
            run("make kind-cluster -C test/e2e/tcc"),
            run("make pull.tctl -C test/e2e/tcc"),
            run("make -C test e2e BUILD_TCTL_BINARY=false | tee /tmp/go-e2e.out"),
            run(
                """go install github.com/jstemmer/go-junit-report@v0.9.1
            mkdir -p /tmp/test-results/e2e
            go-junit-report < /tmp/go-e2e.out > /tmp/test-results/e2e/results.xml"""
            ),
            # run("mkdir -p test/e2e/tcc/build/kind/logs && kind export logs test/e2e/tcc/build/kind/logs"),
        ],
        needs=needs if needs else ["vendor"],
    )


build_jobs = [
    *(
        build_project(name)
        for name in [
            "iam",
            "bridge",
            "teamsync",
            "mpc",
            "tsboperator",
            "onboarding/operator",
            "onboarding/plane",
            "onboarding/repository",
            "tctl",
            "genistio",
            "wasmfetcher",
            "test/services/simple-http",
            "test/services/external-auth",
            "test/services/obs-tester",
        ]
    ),
    build_project("docker/troubleshoot", needs=["build-tctl"]),
]


@env
class Env:
    INTERNAL_HUB = "gcr.io/tetrate-internal-containers"
    HUB = "gcr.io/tetrate-internal-containers"
    GO_VERSION = "1.20.5"
    KIND_VERSION = "v0.11.1"
    K8S_VERSION = "v1.20.15"
    # e2e, will be overriden at test level
    TSB_E2E_TCTL_DEBUG_MODE = "true"
    TSB_E2E_ENABLE_ISTIO_ISOLATION_BOUNDARIES = "false"
    TSB_E2E_GITOPS_ENABLED = "false"
    TSB_E2E_ISTIO_CNI_ENABLED = "false"


e2e_jobs = [
    Job(
        args["name"],
        steps=[
            checkout_depth_0,
            e2e_test_action(
                gcr_json=GCR_READONLY_JSON,
                ssh_key=TETRATE_CI_SSH_PRIVATE_KEY,
                go_version=Env.GO_VERSION,
                kind_version=Env.KIND_VERSION,
                **args,
            ),
        ],
        needs=args.get("needs", ["vendor"]),
    )
    for args in e2e_job_args
]

build_helper_images = Job(
    "build-helper-images",
    steps=[
        checkout,
        setup_gcloud_auth(
            GCP_INTERNAL_CONTAINERS_PROJECT_ID,
            GCP_INTERNAL_CONTAINERS_SERVICE_ACCOUNT_KEY,
        ),
        uses("docker/setup-qemu-action@v1"),
        uses("docker/setup-buildx-action@v1"),
        run("make -C scripts/ci/staging-images publish"),
    ],
)

workflow = Workflow(
    "CircleCI Generated workflow for Build",
    on=branch("master"),
    permissions=Permissions(),
    env=Env(),
    jobs=[
        Job(
            "vendor",
            [
                checkout,
                configure_ssh(),
                setup_go(),
                run("go mod vendor -v"),
                run("tar zcvf archive.tar.gz ./vendor"),
                upload_artifact("archive.tar.gz"),
            ],
        ),
        *milestone(
            "tsb-images",
            *build_jobs,
            build_package("build-onboarding-agent", "oboarding/agent"),
            build_helper_images,
            sync_registries(),
        ),
        *e2e_jobs,
    ],
)


write_actions(".github")
workflow.write(".github/workflows/gha_migration_filtered_build.yaml")
