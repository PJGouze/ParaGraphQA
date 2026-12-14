"""Local command-line interface."""
import argparse
import json
from dataclasses import replace
from pathlib import Path

from . import Catalogue, ExtractionConfig, ValidationBudget, export_dot, extract_patterns, load_kg, recompute_support
from .semantic_profiles import shexer_shacl_profile


def main(argv=None):
    parser = argparse.ArgumentParser(prog="paragraphqa")
    commands = parser.add_subparsers(dest="command", required=True)
    extract = commands.add_parser("extract", help="Discover patterns in a local RDF graph")
    extract.add_argument("--kg", required=True)
    extract.add_argument("--output", required=True, help="JSON or JSON.gz")
    extract.add_argument("--format", choices=("turtle", "nt"))
    extract.add_argument("--ontology")
    extract.add_argument("--profile", choices=("deterministic", "09b", "09c"), default="deterministic")
    extract.add_argument("--config", type=Path, help="JSON ExtractionConfig, overrides profile")
    extract.add_argument("--no-composition", action="store_true")
    extract.add_argument("--shexer-shacl", help="Optional local SHACL export to annotate the catalogue")
    inspect = commands.add_parser("inspect", help="Display one catalogue entry")
    inspect.add_argument("--catalogue", required=True)
    inspect.add_argument("--pattern", required=True)
    inspect.add_argument("--dot")
    validate = commands.add_parser("validate", help="Recompute support for one catalogue entry")
    validate.add_argument("--catalogue", required=True)
    validate.add_argument("--pattern", required=True)
    validate.add_argument("--kg", required=True)
    validate.add_argument("--format", choices=("turtle", "nt"))
    validate.add_argument("--bindings", type=int, default=2500)
    validate.add_argument("--states", type=int, default=16000)
    validate.add_argument("--seconds", type=float)
    from .sampling import MEASURES, STRATA, STRATEGIES

    sample = commands.add_parser("sample", help="Build or replay a structural generation plan")
    sample.add_argument("--catalogue", required=True)
    source = sample.add_mutually_exclusive_group(required=True)
    source.add_argument("--selection", type=Path)
    source.add_argument("--plan", type=Path)
    sample.add_argument("--config", type=Path)
    sample.add_argument("--support-observations", type=Path, help="Exact or incomplete recount observations as JSON")
    sample.add_argument("--strategy", choices=STRATEGIES)
    sample.add_argument("--stratum", choices=STRATA)
    sample.add_argument("--support-measure", choices=MEASURES)
    sample.add_argument("--unavailable", choices=("error", "exclude"))
    sample.add_argument("--target", type=int)
    sample.add_argument("--seed", type=int)
    sample.add_argument("--output", required=True)
    sample.add_argument("--kg", type=Path, help="Matching local graph for optional RDF sampling")
    sample.add_argument("--pattern", help="Selected structural ID for RDF sampling")
    sample.add_argument("--instances", type=Path, help="Separate output for sampled RDF evidence")
    templates = commands.add_parser("templates", help="Generate a bounded formal question template catalogue")
    templates.add_argument("--catalogue", required=True)
    templates.add_argument("--output", required=True, help="JSON or JSON.gz")
    templates.add_argument("--pattern", action="append", help="Structural or semantic ID, repeatable")
    templates.add_argument("--config", type=Path, help="JSON RoleConfig")
    templates.add_argument("--policy", choices=("exhaustive_bounded", "anchored", "ranked"))
    templates.add_argument("--multivariable", action="store_true", help="Enumerate all answer arities within the budgets")
    templates.add_argument("--witness-types-kg", type=Path, help="Matching RDF snapshot for verified typed variants")
    templates.add_argument("--raw", action="store_true", help="Include every examined assignment")
    evaluate = commands.add_parser("evaluate", help="Evaluate annotated formal KGQA instances")
    evaluate.add_argument("--kg", type=Path, required=True)
    evaluate.add_argument("--instances", action="append", type=Path, required=True, help="JSONL, repeatable")
    evaluate.add_argument("--annotations", type=Path, help="JSON evaluation configuration")
    evaluate.add_argument("--capacities", action="append", type=Path, help="JSON capacity array, repeatable")
    evaluate.add_argument("--output", type=Path, required=True)
    compose = commands.add_parser("compose", help="Explore template capacity and evaluate a formal benchmark")
    for option in ("kg", "catalogue", "templates", "config", "output"):
        compose.add_argument("--" + option, type=Path, required=True)
    compose.add_argument("--oracle", type=Path)
    compose.add_argument("--reference", type=Path)
    verbalise = commands.add_parser("verbalise", help="Realize canonical English questions from formal instances")
    verbalise.add_argument("--kg", type=Path, required=True)
    verbalise.add_argument("--ontology", type=Path, help="Optional local Turtle, N-Triples or RDF/XML annotations")
    verbalise.add_argument("--instances", type=Path, required=True, help="JSONL archive or answer-blind groundings")
    verbalise.add_argument("--template", action="append", type=Path, help="Native template JSON, repeatable")
    verbalise.add_argument("--output", type=Path, required=True)
    for name in ("reference", "negatives"):
        action = commands.add_parser(name, help="Build reference answer graphs or verify finite perturbations")
        for option in ("kg", "template", "job", "output"):
            action.add_argument("--" + option, type=Path, required=True)
        action.add_argument("--measure", action="store_true", help="Record non-reproducible timing and RSS")
    profiles = commands.add_parser("profile-capacity", help="Profile verified references per selected template")
    for option in ("kg", "templates", "config", "output"):
        profiles.add_argument("--" + option, type=Path, required=True)
    profiles.add_argument("--template", required=True, action="append", help="Template ID, repeatable")
    profiles.add_argument("--measure", action="store_true")
    controlled = commands.add_parser("compose-verified", help="Allocate a frozen verified population")
    controlled.add_argument("--population", type=Path, required=True, action="append")
    controlled.add_argument("--config", type=Path, required=True)
    controlled.add_argument("--approval", type=Path)
    controlled.add_argument("--output", type=Path, required=True)
    controlled.add_argument("--measure", action="store_true")
    for name in ("validate-questions", "review-questions"):
        action = commands.add_parser(name, help="Generate validated questions or record a review decision")
        for option in ("kg", "instances", "output"):
            action.add_argument("--" + option, type=Path, required=True)
        action.add_argument("--template", type=Path, action="append", required=True)
        action.add_argument("--ontology", type=Path)
        if name == "validate-questions":
            action.add_argument("--config", type=Path, required=True)
            action.add_argument("--measure", action="store_true")
        else:
            action.add_argument("--report", type=Path, required=True)
            action.add_argument("--action", type=Path, required=True)
    explore = commands.add_parser("explore", help="Launch the optional local ParaGraphQA Explorer")
    explore.add_argument("--port", type=int, default=8501)
    explore.add_argument("--kg", type=Path, help="Local RDF file to open at startup")
    explore.add_argument("--catalogue", type=Path, help="Local JSON or JSON.gz catalogue to open at startup")
    from .dataset import register_cli

    register_cli(commands)
    from .snapshot_identity import add_argument, require_same

    for name in ("extract", "validate", "sample", "templates", "reference", "negatives",
                 "profile-capacity", "compose", "validate-questions", "review-questions", "dataset-build"):
        add_argument(commands.choices[name])
    args = parser.parse_args(argv)
    try:
        if args.command in ("dataset-build", "dataset-validate"):
            from .dataset import run_cli

            run_cli(args)
            return 0
        if args.command in ("validate-questions", "review-questions"):
            from .verbalisation.workflow import cli_run

            cli_run(args)
            return 0
        if args.command in ("profile-capacity", "compose-verified"):
            from .sampling.controlled_cli import export, profile_job, read

            config = read(args.config)
            if args.command == "profile-capacity":
                from .templates.catalogue import TemplateCatalogue

                result = profile_job(load_kg(args.kg, canonicalization=args.canonicalization), TemplateCatalogue.load(args.templates),
                                     args.template, config, measure=args.measure)
                inputs = (args.kg, args.templates, args.config)
            else:
                from .sampling.controlled_composer import compose_verified

                result = compose_verified([read(path) for path in args.population], config,
                                          approval=read(args.approval) if args.approval else None,
                                          measure=args.measure)
                inputs = [*args.population, args.config] + ([args.approval] if args.approval else [])
            export(args.output, result, inputs)
            return 0
        if args.command in ("reference", "negatives"):
            from .templates.reference_cli import run

            run(args.kg, args.template, args.job, args.output, negative=args.command == "negatives",
                measure=args.measure, canonicalization=args.canonicalization)
            return 0
        if args.command == "verbalise":
            from .verbalisation.cli import run

            run(args.kg, args.ontology, args.instances, args.template or [], args.output)
            return 0
        if args.command == "compose":
            from .sampling.capacity_composer import compose
            from .templates.catalogue import TemplateCatalogue

            inputs = (args.kg, args.catalogue, args.templates, args.config, args.oracle, args.reference)
            if args.output.resolve() in {path.resolve() for path in inputs if path}:
                raise ValueError("Use a distinct destination for the composition report")
            report = compose(load_kg(args.kg, canonicalization=args.canonicalization), Catalogue.load(args.catalogue),
                             TemplateCatalogue.load(args.templates), json.loads(args.config.read_text()),
                             oracle=json.loads(args.oracle.read_text()) if args.oracle else None,
                             reference=json.loads(args.reference.read_text()) if args.reference else None)
            args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            return 0
        if args.command == "evaluate":
            from .evaluation import evaluate, load_instances

            inputs = [args.kg, *args.instances, *(args.capacities or [])]
            if args.annotations:
                inputs.append(args.annotations)
            if args.output.resolve() in {source.resolve() for source in inputs}:
                raise ValueError("Use a distinct destination for the evaluation report")
            annotations = json.loads(args.annotations.read_text()) if args.annotations else None
            capacities = [row for path in args.capacities for row in json.loads(path.read_text())] if args.capacities else None
            report = evaluate(load_kg(args.kg), (row for path in args.instances for row in load_instances(path)),
                              annotations=annotations, capacities=capacities)
            args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            return 0
        if args.command == "explore":
            from .explorer import launch

            return launch(args.port, kg=args.kg, catalogue=args.catalogue)
        if args.command == "extract":
            config = (ExtractionConfig.from_dict(json.loads(args.config.read_text())) if args.config
                      else ExtractionConfig.profile(args.profile))
            if args.no_composition:
                config = replace(config, composition=False)
            kg = load_kg(args.kg, format=args.format, ontology=args.ontology, canonicalization=args.canonicalization)
            profile = shexer_shacl_profile(args.shexer_shacl) if args.shexer_shacl else None
            catalogue = extract_patterns(kg, config, semantic_profile=profile)
            catalogue.export(args.output)
            print(json.dumps(catalogue.document["statistics"], ensure_ascii=False))
            return 0
        catalogue = Catalogue.load(args.catalogue)
        if args.command == "templates":
            from .templates.catalogue import generate_template_catalogue
            from .templates.role_assignment import RoleConfig

            config = json.loads(args.config.read_text()) if args.config else {}
            if args.policy:
                config["policy"] = args.policy
            if Path(args.catalogue).resolve() == Path(args.output).resolve():
                raise ValueError("Use a distinct destination for the template catalogue")
            if args.multivariable or args.witness_types_kg:
                config["multivariable"] = True
            result = generate_template_catalogue(
                catalogue, args.pattern, RoleConfig(**config), raw=args.raw,
                typing_kg=(load_kg(args.witness_types_kg, canonicalization=args.canonicalization)
                           if args.witness_types_kg else None),
            )
            result.export(args.output)
            print(json.dumps(result.document["statistics"], ensure_ascii=False))
            return 0
        if args.command == "sample":
            from .sampling import build_plan, config_from_dict, load_plan, sample_instantiations, save_plan

            overrides = {key: getattr(args, key) for key in
                         ("strategy", "stratum", "support_measure", "unavailable", "target", "seed")
                         if getattr(args, key) is not None}
            if args.plan:
                if args.config or args.support_observations or overrides:
                    raise ValueError("A generation plan already contains its configuration")
                plan = load_plan(catalogue, args.plan)
            else:
                config = json.loads(args.config.read_text()) if args.config else {}
                observed = json.loads(args.support_observations.read_text()) if args.support_observations else None
                plan = build_plan(catalogue, json.loads(args.selection.read_text()),
                                  config_from_dict(config | overrides), observed)
            sampling_options = (args.kg, args.pattern, args.instances)
            if any(sampling_options):
                if not all(sampling_options) or args.pattern not in plan["selection"]["pattern_ids"]:
                    raise ValueError("RDF sampling requires --kg, --pattern (selected), and --instances")
                if args.instances.resolve() == Path(args.output).resolve():
                    raise ValueError("Use distinct destinations for plans and RDF samples")
                evidence = sample_instantiations(load_kg(args.kg, canonicalization=args.canonicalization), catalogue, args.pattern,
                                                 config_from_dict(plan["configuration"]))
                args.instances.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            save_plan(catalogue, plan, args.output)
            return 0
        if args.command == "inspect":
            data = catalogue.inspect(args.pattern)
            if args.dot:
                export_dot(data["graph"], args.dot)
        else:
            kg = load_kg(args.kg, format=args.format, canonicalization=args.canonicalization)
            require_same(kg.metadata, catalogue.document["kg"])
            if kg.metadata["graph_sha256"] != catalogue.document["kg"]["graph_sha256"]:
                raise ValueError("The RDF graph fingerprint differs from the catalogue")
            budget = ValidationBudget(bindings=args.bindings, states=args.states, seconds=args.seconds)
            data = recompute_support(kg, catalogue.pattern(args.pattern), budget)
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError, TypeError, KeyError, ZeroDivisionError) as error:
        parser.exit(2, f"paragraphqa: {error}\n")


if __name__ == "__main__":
    main()
