"""Local CLI for bounded instance export from a 12-B catalogue."""
import argparse
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from ..configuration import ValidationBudget
from ..ingestion import load_kg
from .catalogue import TemplateCatalogue
from .instance_model import json_bytes
from .instantiation import InstantiationConfig, instantiate_catalogue


def main(argv=None):
    parser = argparse.ArgumentParser(prog="paragraphqa instantiate")
    parser.add_argument("--kg", type=Path, required=True)
    parser.add_argument("--templates", type=Path, required=True)
    parser.add_argument("--template", action="append", help="Template ID, repeatable")
    parser.add_argument("--config", type=Path)
    parser.add_argument("--output", type=Path, required=True, help="Instance NDJSON")
    parser.add_argument("--capacities", type=Path, help="Separate capacity NDJSON")
    args = parser.parse_args(argv)
    temp_files = []
    try:
        paths = [args.kg, args.templates, args.output]
        if args.capacities:
            paths.append(args.capacities)
        if len({path.resolve() for path in paths}) != len(paths):
            raise ValueError("Use distinct input and output paths")
        raw = json.loads(args.config.read_text()) if args.config else {}
        for key in ("discovery", "evidence"):
            if key in raw:
                raw[key] = ValidationBudget(**raw[key])
        config = InstantiationConfig(**raw)
        kg = load_kg(args.kg)
        catalogue = TemplateCatalogue.load(args.templates)
        # Both destinations are written only after a successful run.
        for dest in (args.output, args.capacities):
            if dest:
                temp_files.append((NamedTemporaryFile(dir=dest.parent, delete=False), dest))
        examined = emitted = 0
        for result in instantiate_catalogue(kg, catalogue, args.template, config):
            for instance in result.pop("instances"):
                temp_files[0][0].write(json_bytes(instance))
                emitted += 1
            if args.capacities:
                temp_files[1][0].write(json_bytes(result))
            examined += 1
        for temp, destination in temp_files:
            temp.close()
            Path(temp.name).replace(destination)
        print(json.dumps({"templates_examined": examined, "instances_emitted": emitted}))
        return 0
    except (ValueError, TypeError, KeyError, OSError) as exc:
        parser.exit(2, f"paragraphqa instantiate: {exc}\n")
    finally:
        for temp, _ in temp_files:
            temp.close()
            Path(temp.name).unlink(missing_ok=True)


if __name__ == "__main__":
    main()
