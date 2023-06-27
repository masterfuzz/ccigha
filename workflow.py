from gha import *

checkout = uses("actions/checkout@v3")
configure_ssh = uses(
    "./.github/actions/configure-ssh",
    **{"ssh-private-key": secret("TETRATE_CI_SSH_PRIVATE_KEY")},
)
setup_go = uses("actions/setup-go@v4", **{"go-version": "1.20.5"})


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
            "INTERNAL_HUB": "gcr.io/tetrate-internal-containers",
        },
        steps=[
            checkout,
            configure_ssh,
            setup_go,
            setup_gcloud_auth(
                secret("GCP_INTERNAL_CONTAINERS_PROJECT_ID"),
                secret("GCP_INTERNAL_CONTAINERS_SERVICE_ACCOUNT_KEY"),
            ),
            run("mkdir -p ./workspace"),
            uses("docker/setup-qemu-action@v1"),
            uses("docker/setup-buildx-action@v1"),
            run(f"make docker-push -C {project}"),
        ],
        needs=needs if needs else ["vendor"],
    )


workflow = Workflow(
    "CircleCI Generated workflow for Build",
    on=branch("master"),
    permissions=Permissions(),
    jobs=[
        Job(
            "vendor",
            [
                checkout,
                configure_ssh,
                setup_go,
                run("go mod vendor -v"),
                run("tar zcvf archive.tar.gz ./vendor"),
                uses("actions/upload-artifact@v3", path="archive.tar.gz"),
            ],
        ),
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
    ],
)


write_actions(".github")
workflow.write(".github/workflows/gha_migration_filtered_build.yaml")
