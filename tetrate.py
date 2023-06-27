import actions
from convert import Converter

cci_workflow_file = "old-circleci/workflows.yml"
github_directory = "gha_testing"
print(f"Load circle ci workflow file from {cci_workflow_file}")
with open(cci_workflow_file) as fh:
    converter = Converter.load(fh)

converter.ssh_key = "TETRATE_CI_SSH_PRIVATE_KEY"
converter.runs_on = ["self-hosted", "linux", "arc", "x64"]

# action overrides
converter.action_map.update(
    {
        "docker-login-to-gcloud": [
            {
                "uses": "docker/login-action@v2",
                "with": {
                    "registry": "gcr.io",
                    "username": "_json_key",
                    "password": "${{ secrets.GCR_READONLY_JSON }}",
                },
            }
        ],
        "setup-docker-and-login-to-gcr": [
            {
                "uses": "google-github-actions/setup-gcloud@v1",
                "with": {
                    "version": "latest",
                    "export_default_credentials": "true",
                    "credentials_file_path": ".gha/temp-credentials.json",
                    "project_id": "${{ secrets.GCP_INTERNAL_CONTAINERS_PROJECT_ID }}",
                    "service_account_key": "${{ secrets.GCP_INTERNAL_CONTAINERS_SERVICE_ACCOUNT_KEY }}",
                },
            },
            {
                "run": "gcloud auth configure-docker"
                # "uses": "docker/login-action@v2",
                # "with": {
                #     "registry": "gcr.io",
                #     "username": "_json_key",
                #     "password": "${{ secrets.GCR_READONLY_JSON }}",
                # },
            },
        ],
        "install-go": lambda _, p: actions.setup_go(
            p.get("pipeline", {}).get("go-version", "1.20")
        ),
    }
)

converter.container_setup_steps.update(
    {
        "cimg/go": actions.setup_go,
        "google/cloud-sdk": lambda tag: actions.setup_gcloud(tag.split("-")[0]),
    }
)

print(converter.action_map)


converter.export(github_directory, ["e2e"])

print("done")
