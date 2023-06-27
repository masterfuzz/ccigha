import os
import ruamel.yaml
from actions import configure_ssh, setup_gcloud, setup_go
from helpers import fix_path, image_map, replace_parameters

ruamel.yaml.representer.RoundTripRepresenter.ignore_aliases = lambda x, y: True
from ruamel.yaml import YAML


class Converter:
    def __init__(self, cci_pipeline) -> None:
        self.cci_pipeline = cci_pipeline
        self.cci_orbs = self.cci_pipeline["orbs"]
        self.cci_workflows = self.cci_pipeline["workflows"]
        self.cci_commands = self.cci_pipeline["commands"]
        self.cci_job_templates = self.cci_pipeline["jobs"]
        self.cci_executors = self.cci_pipeline["executors"]
        self.ssh_key = None
        self.runs_on = "ubuntu-latest"
        self.action_map = {}
        self.container_setup_steps = {}

    @staticmethod
    def load(fh):
        return Converter(YAML(typ="safe", pure=True).load(fh))

    def export(self, github_directory, filter=None):
        print(
            f"Writing converting commands to actions and writing to {github_directory}/actions"
        )
        for command in self.cci_commands:
            if command == "early-terminate":
                continue
            self.write_command(command, github_directory)

        for wf_name, workflow in self.cci_workflows.items():
            if wf_name == "version":
                continue
            print(f"Converting workflow {wf_name}")
            gh_workflow = self.convert_workflow(wf_name, workflow)

            if filter:
                gh_workflow = self.filter_workflow(gh_workflow, filter)
            fpath = os.path.join(
                github_directory,
                "workflows",
                f"gha_migration_{'filtered_' if filter else ''}{wf_name}.yaml",
            )
            print(f"write workflow with {len(gh_workflow['jobs'])} jobs to {fpath}")
            with open(
                fpath,
                "w",
            ) as fh:
                YAML().dump(gh_workflow, fh)

    def convert_workflow(self, wf_name, workflow):
        parameters = {
            "pipeline": {
                key: value.get("default", "")
                for key, value in self.cci_pipeline["parameters"].items()
            }
        }

        gh_jobs = {}
        gh_workflow = {
            "name": f"CircleCI Generated workflow for {wf_name.capitalize()}",
            "on": {
                "pull_request": {"branches": ["master"]},
                "workflow_dispatch": {},
            },
            "permissions": {"contents": "read", "actions": "write"},
            "jobs": gh_jobs,
        }

        for cci_job in workflow["jobs"]:
            name, gh_job = self.convert_job(cci_job, parameters)
            gh_jobs[name] = gh_job

        return gh_workflow

    def convert_job(self, cci_job, parameters):
        template_name = list(cci_job.keys())[0]
        cci_job = cci_job[template_name]
        name = cci_job.get("name", template_name)
        gh_job = {
            "name": name,
            "runs-on": self.runs_on,
        }
        self.expand_template(gh_job, template_name, dict(**parameters, **cci_job))
        # if executor := self.cci_job_templates[template_name].get("executor"):
        #     # self.set_executor(gh_job, executor, parameters)
        #     self.setup_job()
        if requires := cci_job.get("requires"):
            gh_job["needs"] = requires
        return name, gh_job

    def set_executor(self, gh_job, executor_name, parameters):
        if containers := self.cci_executors[executor_name].get("docker"):
            main = containers[0]
            gh_job["container"] = {
                "image": image_map(replace_parameters(main["image"], parameters))
            }
            if env := main.get("environment"):
                gh_job["env"] = {
                    k: replace_parameters(v, parameters) for k, v in env.items()
                }
            if containers[1:]:
                gh_job["services"] = {
                    container["name"]: {
                        "image": image_map(
                            replace_parameters(container["image"], parameters)
                        ),
                        "env": container.get("environment", {}),
                    }
                    for container in containers[1:]
                }
        else:
            print(f"non container executor for {gh_job['name']}")
        if workdir := self.cci_executors[executor_name].get("working_directory"):
            if workdir != "~/tetrate":
                gh_job["defaults"] = {"run": {"working-directory": fix_path(workdir)}}

    def _container_setup(self, executor, parameters):
        if containers := self.cci_executors[executor].get("docker"):
            main = containers[0]
            image = replace_parameters(main["image"], parameters)
            repo, tag = image.split(":")
            if repo in self.container_setup_steps:
                return self.container_setup_steps[repo](tag)
            # todo: service containers
        return []

    def expand_template(self, gh_job, template_name, parameters):
        # steps = ssh_actions.copy()
        template = self.cci_job_templates[template_name]
        if env := template.get("environment"):
            gh_job["env"] = {
                k: replace_parameters(v, parameters) for k, v in env.items()
            }
        steps = [{"uses": "actions/checkout@v3"}] + self.ssh_action()
        if executor := self.cci_job_templates[template_name].get("executor"):
            steps += self._container_setup(executor, parameters)
        for step in template["steps"]:
            steps += self.expand_step(step, parameters)
        gh_job["steps"] = steps

    def expand_step(self, step, parameters, conditional=None):
        steps = self._expand_step(step, parameters, conditional)
        return [
            {k: replace_parameters(v, parameters) for k, v in step.items()}
            for step in steps
        ]

    def _expand_step(
        self,
        step,
        parameters,
        conditional,
    ):
        if type(step) == str:
            match step:
                case _ if step in self.action_map:
                    a = self.action_map[step]
                    if callable(a):
                        return a(step, parameters)
                    else:
                        return a
                case "early-terminate":
                    return [
                        {
                            "name": "Early terminate",
                            "run": "echo This would terminate the job early if it worked"
                            # "run": "gh run cancel ${{ github.run_id }} && gh run watch ${{ github.run_id }}",
                            # "shell": "sh",
                            # "env": {"GITHUB_TOKEN": "${{ secrets.GITHUB_TOKEN }}"},
                        }
                    ]
                case _ if "/" in step:
                    return [{"uses": step}]  # is orb
                case _ if step in self.cci_commands:
                    return [{"uses": f"./.github/actions/{step}"}]
                case "checkout":
                    # return [{"run": "echo checkout here", "shell": "sh"}]
                    return []
                case _:
                    print(f"unhandled step '{step}'")
                    return []

        step_type = list(step.keys())[0]
        match step_type:
            case _ if step_type in self.action_map:
                a = self.action_map[step_type]
                if callable(a):
                    return a(step[step_type], parameters)
                return a
            case "when":
                # print(f"?? {step_type}")
                if conditional:
                    print("double conditional step, can't handle")
                return [
                    x
                    for s in step[step_type]["steps"]
                    for x in self.expand_step(
                        s,
                        parameters,
                        conditional=step[step_type]["condition"],
                    )
                ]

            case "run":
                if type(step["run"]) == str:
                    return [{"run": step["run"], "shell": "bash"}]
                run = {
                    "run": step["run"]["command"],
                    "shell": "bash",
                }
                if name := step["run"].get("name"):
                    run["name"] = name
                if env := step["run"].get("environment"):
                    run["env"] = env
                if "$BASH_ENV" in step["run"]["command"]:
                    run["env"] = dict(**run.get("env", {}), BASH_ENV="./bash_env")
                return [run]
            case _ if "/" in step_type:
                return [{"uses": step_type, "with": step[step_type]}]
            case "persist_to_workspace":
                artifacts = []
                for path in step[step_type]["paths"]:
                    artifacts += [
                        {
                            "run": f"tar zcvf archive.tar.gz {step[step_type]['root']}/{path}",
                        },
                        {
                            "uses": "actions/upload-artifact@v3",
                            "with": {
                                "path": "archive.tar.gz",
                            },
                        },
                    ]
                return artifacts
            case "store_artifacts":
                return [
                    {
                        "uses": "actions/upload-artifact@v3",
                        "with": {
                            "name": "unique_name",
                            "path": step[step_type]["path"],
                        },
                    }
                ]
            case "store_test_results":
                return [
                    {
                        "uses": "actions/upload-artifact@v3",
                        "with": {
                            "name": "unique_name",
                            "path": step[step_type]["path"],
                            "note": "test result",
                        },
                    }
                ]
            case "attach_workspace":
                return [{"uses": "actions/download-artifact@v3"}]
            case "setup_remote_docker":
                return [
                    {
                        "run": f"echo setup remote docker here. {step[step_type]['version']}",
                        "shell": "bash",
                    }
                    # {
                    #     "uses": "circle_ci_magic/setup_remote_docker",
                    #     "with": step[step_type],
                    # }
                ]
            case _ if step_type in self.cci_commands:
                return [
                    {"uses": f"./.github/actions/{step_type}", "with": step[step_type]}
                ]
                # return expand_command(
                #     step_type, workflow_parameters, job_parameters, step[step_type]
                # )
            case _:
                print(f"?? {step_type}")
                return []

    def write_command(self, command_name, github_directory):
        command = self.cci_commands[command_name]
        command_steps = command["steps"]
        action = {
            "name": command_name,
            "description": command.get("desciption", command_name),
        }
        parameters = {}
        if params := command.get("parameters"):
            action["inputs"] = {
                n: {k: v for k, v in p.items() if k != "type"}
                for n, p in params.items()
            }
            parameters = {k: f"${{{{ inputs.{k} }}}}" for k in params}
        action["runs"] = {
            "using": "composite",
            "steps": [
                s for step in command_steps for s in self.expand_step(step, parameters)
            ],
        }

        action_dir = os.path.join(github_directory, "actions", command_name)
        os.makedirs(action_dir, exist_ok=True)
        with open(os.path.join(action_dir, "action.yaml"), "w") as fh:
            YAML().dump(action, fh)

    def filter_workflow(self, gh_workflow, filter):
        def transitive_dependents(of):
            yield of
            if deps := gh_workflow["jobs"][of].get("needs"):
                for dep in deps:
                    yield from transitive_dependents(dep)

        filter = set(d for f in filter for d in transitive_dependents(f))

        gh_workflow = gh_workflow.copy()
        gh_workflow["jobs"] = {
            name: job for name, job in gh_workflow["jobs"].items() if name in filter
        }
        return gh_workflow

    def ssh_action(self):
        return configure_ssh(self.ssh_key) if self.ssh_key else []


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("workflow_file", help="Path to CircleCI workflow file")
    ap.add_argument("github_directory", help="Path to a .github directory for export")
    ap.add_argument(
        "-s",
        "--ssh-key",
        default=None,
        help="Name of a github secret for injecting ssh private key",
    )
    ap.add_argument(
        "-r",
        "--runs-on",
        help="Override runs-on (defaults to ubuntu-latest)",
        default="ubuntu-latest",
    )
    ap.add_argument(
        "-R",
        "--runner-labels",
        help="Override runs-on with runner labels seperated by commas",
    )
    ap.add_argument("filter", nargs="*", help="Optional allowlist of jobs for export")
    args = ap.parse_args()

    cci_workflow_file = args.workflow_file
    github_directory = args.github_directory
    print(f"Load circle ci workflow file from {cci_workflow_file}")
    with open(cci_workflow_file) as fh:
        converter = Converter.load(fh)
    converter.ssh_key = args.ssh_key
    if args.runner_labels:
        converter.runs_on = args.runner_labels.split(",")
    else:
        converter.runs_on = args.runs_on
    converter.export(github_directory, args.filter)
    print("done")
