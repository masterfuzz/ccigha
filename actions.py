def setup_go(version):
    return [{"uses": "actions/setup-go@v4", "with": {"go-version": version}}]


def configure_ssh(key):
    return [
        {
            "uses": "./.github/actions/configure-ssh",
            "with": {"ssh-private-key": f"${{{{ secrets.{key} }}}}"},
        },
    ]


def setup_gcloud(version):
    return [
        {"uses": "google-github-actions/setup-gcloud@v1", "with": {"version": version}}
    ]
