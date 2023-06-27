import re


def replace_parameters(item, parameters) -> str:
    if type(item) == dict:
        return {k: replace_parameters(v, parameters) for k, v in item.items()}
    if type(item) != str:
        return item

    if "<<" not in item:
        return item

    def replacer(m: re.Match):
        ident = m.group(1).strip().split(".")
        if ident[0] == "pipeline":
            return str(
                parameters.get("pipeline", {}).get(
                    ident[-1], f"${{{{ inputs.{ident[-1]} }}}}"
                )
            )
        return str(parameters.get(ident[-1], f"${{{{ inputs.{ident[-1]} }}}}"))

    return re.sub(r"<<\s*([^>]+)\s*>>", replacer, item)


def fix_path(path: str) -> str:
    return path.replace("~", "..")


def image_map(image: str) -> str:
    repo, tag = image.split(":")
    match repo:
        case "cimg/go":
            return "golang:" + tag
        case _ if "cimg/" in repo:
            return repo.split("/")[1] + ":" + tag
        case _:
            # print(f"warn: {repo}:{tag}")
            return image
