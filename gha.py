import os
import inspect
import ruamel.yaml

ruamel.yaml.representer.RoundTripRepresenter.ignore_aliases = lambda x, y: True
from ruamel.yaml import YAML

from dataclasses import dataclass, field

_ACTIONS = {}


@dataclass
class Trigger:
    pull_request: dict[str, list[str]]
    workflow_dispatch: None | dict = None

    def render(self):
        trigger = {
            "pull_request": self.pull_request,
        }
        if self.workflow_dispatch:
            trigger["workflow_dispatch"] = self.workflow_dispatch
        return trigger


@dataclass
class Permissions:
    contents = "read"
    actions = "write"

    def render(self):
        return {"contents": self.contents, "actions": self.actions}


def branch(*branches: list[str]) -> Trigger:
    return Trigger(pull_request={"branches": branches})


class Step:
    def __init__(self, **kwargs) -> None:
        self.kwargs = kwargs

    def render(self):
        return {
            k: v.render() if hasattr(v, "render") else v for k, v in self.kwargs.items()
        }


# def env(name):
#     return f"${{{{ env.{name} }}}}"


@dataclass
class Job:
    name: str
    steps: list[Step]
    runs_on: list[str] = field(
        default_factory=lambda: ["self-hosted", "linux", "arc", "x64"]
    )
    env: dict[str, str] = None
    needs: list["Job"] = None

    def render(self):
        job = {
            "name": self.name,
            "steps": [s.render() if hasattr(s, "render") else s for s in self.steps],
            "runs-on": self.runs_on,
        }
        if self.env:
            job["env"] = self.env

        if self.needs:
            job["needs"] = [n.name if type(n) == Job else n for n in self.needs]
        return job


@dataclass
class Workflow:
    name: str
    on: Trigger
    jobs: list[Job]
    permissions: Permissions | None = None
    env: dict[str, str] | None = None

    def render(self):
        workflow = {
            "name": self.name,
            "on": self.on.render(),
            "jobs": {j.name: j.render() for j in self.jobs},
        }

        if self.permissions:
            workflow["permissions"] = self.permissions.render()
        if self.env:
            if type(self.env) == dict:
                workflow["env"] = self.env
            else:
                workflow["env"] = self.env._defaults
        return workflow

    def write(self, fname):
        with open(fname, "w") as fh:
            YAML().dump(self.render(), fh)


def var(description, default=None):
    if default:
        return {"description": description, "default": default}
    return {"description": description, "required": True}


def uses(_uses, _id=None, **args):
    if args:
        s = Step(uses=_uses, **{"with": args})
    else:
        s = Step(uses=_uses)
    if _id:
        s.kwargs["id"] = _id
    return s


def run(command, _id=None, shell="bash", env=None, name=None):
    r = {"run": command, "shell": shell}
    if _id:
        r["id"] = _id
    if env:
        r["env"] = env
    if name:
        r["name"] = name
    return r


def secret(key):
    return f"${{{{ secrets.{key} }}}}"


def action(step_func):
    sig = inspect.signature(step_func)
    docs = inspect.getdoc(step_func)
    desc, *args = docs.splitlines()

    action = {
        "name": step_func.__name__,
        "description": desc,
        "runs": {
            "using": "composite",
            "steps": step_func(
                **{
                    p.name: f"${{{{ inputs.{p.name} }}}}"
                    for p in sig.parameters.values()
                }
            ),
        },
    }
    _ACTIONS[step_func.__name__] = action
    if len(sig.parameters):
        action["inputs"] = {}
        docs = {k.strip(): v.strip() for k, v in (a.split(":") for a in args[1:])}
        for param in sig.parameters.values():
            d = param.default
            if type(d) == str:
                action["inputs"][param.name] = var(
                    docs[param.name], default=param.default
                )
            else:
                action["inputs"][param.name] = var(docs[param.name])

        def wrap(*args, **kwargs):
            # if len(args) + len(kwargs) != len(sig.parameters):
            #     raise ValueError(f"")
            _with = {
                p.name: args[i] if i < len(args) else p.default
                for i, p in enumerate(sig.parameters.values())
            }
            _with.update(kwargs)
            for k, v in _with.items():
                if v == inspect._empty:
                    raise ValueError(f"Missing required input {k}")
            _with = {k: v for k, v in _with.items() if k in sig.parameters}

            return {"uses": f"./.github/actions/{step_func.__name__}", "with": _with}

        return wrap

    def wrap():
        return {"uses": f"./.github/actions/{step_func.__name__}"}

    return wrap


def write_actions(path):
    for name, steps in _ACTIONS.items():
        print(f"write action {name}")
        os.makedirs(os.path.join(path, "actions", name), exist_ok=True)
        steps["runs"]["steps"] = [
            s.render() if hasattr(s, "render") else s for s in steps["runs"]["steps"]
        ]
        with open(os.path.join(path, "actions", name, "action.yaml"), "w") as fh:
            YAML().dump(steps, fh)


def milestone(name: str, *jobs: list[Job]) -> list[Job]:
    return [
        *jobs,
        Job(
            name,
            steps=[run(f"echo milestone {name} reached!")],
            needs=[j.name for j in jobs],
        ),
    ]


def env(cls):
    cls._defaults = {}
    for k in dir(cls):
        if k.startswith("_"):
            continue
        cls._defaults[k] = getattr(cls, k)
        setattr(cls, k, f"${{{{ env.{k} }}}}")
    return cls
