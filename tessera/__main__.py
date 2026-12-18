import json
import sys
from datetime import datetime
from pathlib import Path
import click
import yaml
import logging

from tessera import analyze, core
from tessera.const import BUILD_DIR, RUN_CONFIG_FILE, RUNS_DIR
from tessera.steps import STAGES
from tessera import scaffold
from tessera import package

# Use defaults from config.yaml
run_conf = yaml.safe_load(Path(RUN_CONFIG_FILE).read_text())

LOG_FORMAT = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")

# Set up logging to the screen; only a run also keeps a log beside the builds
logging.basicConfig(level=logging.INFO, handlers=[logging.StreamHandler()])
logging.getLogger().handlers[0].setFormatter(LOG_FORMAT)

CONTEXT_SETTINGS = {"help_option_names": ["-h", "--help"]}


@click.group(context_settings=CONTEXT_SETTINGS)
def app():
    pass

@app.command()
@click.argument('kernel')
@click.option('--threads', '-t', default=run_conf.get('total_threads', 8), type=int, help='Total number of threads.')
@click.option('--threads-per-process', '-p', default=run_conf.get('threads_per_process', 1), type=int, help='Threads per process.')
@click.option('--sweep', '-s', type=str, required=True, help='Sweep file.')
@click.option('--from', 'frm', type=click.Choice(STAGES), default=run_conf.get('frm', 'gen'),
              help='The stage to start at, reusing what an earlier run built.')
@click.option('--to', type=click.Choice(STAGES), default=run_conf.get('to', 'rtl'),
              help='The stage to stop after.')
@click.option('--only', type=click.Choice(STAGES), default=None,
              help='Run one stage alone, reusing what an earlier run built.')
@click.option('--resume', is_flag=True,
              help='Redo only the designs a step did not finish, the target kernel included.')
@click.option('--designs', default=None, metavar='HASH,...',
              help='Build only these designs of the kernel (a unique hash prefix is enough), '
                   'and the children they need.')
@click.option('--verbose', '-v', is_flag=True, help='Show debug logging.')
def run(kernel, threads, threads_per_process, sweep, frm, to, only, resume, designs, verbose):
    if verbose:
        logging.getLogger().setLevel(logging.DEBUG)
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    start = datetime.now()
    run_path = RUNS_DIR / f"run_{start:%Y%m%d_%H%M%S}"
    log_file = logging.FileHandler(run_path.with_suffix(".log"))
    log_file.setFormatter(LOG_FORMAT)
    logging.getLogger().addHandler(log_file)

    # Written even when the run stops early, so results never need the log scraped;
    # ok stays false when the run raised before it finished
    record = {"command": ["tessera", *sys.argv[1:]], "start": start.isoformat(timespec="seconds"),
              "end": None, "ok": False}
    ok = False
    try:
        ok = core.run(
            kernel=kernel,
            threads=threads,
            threads_per_process=threads_per_process,
            sweep=sweep,
            frm=frm,
            to=to,
            only=only,
            resume=resume,
            designs=[h.strip() for h in designs.split(",") if h.strip()] if designs else None,
            record=record,
        )
    finally:
        record.update(end=datetime.now().isoformat(timespec="seconds"), ok=ok)
        run_path.with_suffix(".json").write_text(json.dumps(record, indent=2) + "\n")
    # A failed design shows in the exit code, not only in the log
    if not ok:
        sys.exit(1)

@app.command("analyze")
@click.argument('kernel')
@click.option('--where', '-w', multiple=True, metavar='PARAM=VALUE',
              help='Only show designs with this parameter, repeatable.')
@click.option('--csv', type=click.Path(), help='Also write the rows to this file.')
@click.option('--all-columns', is_flag=True, help='Show columns that hold nothing.')
@click.option('--build', default=str(BUILD_DIR), type=click.Path(),
              help='Build directory to read, for keeping older runs aside.')
@click.option('--pareto', is_flag=True,
              help='Only show designs no other design of their kernel_key beats on area and latency.')
@click.option('--pareto-by', metavar='AXES',
              help=f'Comma separated axes for --pareto, from {",".join(analyze.PARETO_AXES)}. Implies --pareto.')
@click.option('--json', 'as_json', is_flag=True,
              help="Print the rows as JSON, with each design's hash and finished steps.")
@click.option('--passed', metavar='STAGES',
              help=f'Comma separated stages a design must have passed, from {",".join(STAGES)}.')
@click.option('--best', metavar='METRIC',
              help='Only show the best correct design of each kernel_key, by the smallest METRIC.')
@click.option('--tie', metavar='PERCENT',
              help='With --best, count designs within PERCENT of the best as equal, e.g. 3%.')
@click.option('--then', metavar='METRIC', help='With --best, pick among equal designs by the smallest METRIC.')
def analyze_cmd(kernel, where, csv, all_columns, build, pareto, pareto_by, as_json, passed, best, tie, then):
    "Show what a sweep measured, one row per design"
    axes = pareto_by.split(",") if pareto_by else ("area", "latency") if pareto else None
    unknown = set(axes or ()) - set(analyze.PARETO_AXES)
    if unknown:
        raise click.BadParameter(f"unknown axes {sorted(unknown)}", param_hint="--pareto-by")
    stages = passed.split(",") if passed else ()
    unknown = set(stages) - set(STAGES)
    if unknown:
        raise click.BadParameter(f"unknown stages {sorted(unknown)}, valid: {','.join(STAGES)}",
                                 param_hint="--passed")
    if not best and (tie or then):
        raise click.UsageError(f"{'--tie' if tie else '--then'} needs --best")
    for hint, metric in (("--best", best), ("--then", then)):
        if metric and metric not in analyze.RANK_METRICS:
            raise click.BadParameter(f"unknown metric {metric!r}, valid: {', '.join(analyze.RANK_METRICS)}",
                                     param_hint=hint)
    try:
        tie = float(tie.rstrip("%")) if tie else 0
    except ValueError:
        raise click.BadParameter(f"{tie!r} is not a percent", param_hint="--tie")
    rows = analyze.run(kernel, where, csv, all_columns, build, axes, details=as_json,
                       passed=stages, best=best, tie=tie, then=then)

    # Only the JSON goes to stdout, so it parses as it is
    if as_json:
        click.echo(json.dumps(rows, indent=2))
    else:
        click.echo(analyze.table(rows))
        if rows:
            click.echo(f"\n{len(rows)} design{'s' if len(rows) > 1 else ''}")
    if csv:
        click.echo(f"CSV written to {csv}", err=as_json)


@app.command()
@click.argument('kernel')
@click.argument('level')
@click.option('--rtl', is_flag=True, help='Scaffold a pure-RTL kernel with rtl_org.')
@click.option('--force', '-f', is_flag=True, help='Overwrite existing kernel.')
def new(kernel, level, rtl, force):
    scaffold.new(kernel, level, force=force, rtl=rtl)

@app.command("pack")
@click.argument('kernel')
@click.argument('design_hash')
@click.option('--out', '-o', default=".", type=click.Path(), help='Folder for the archive.')
@click.option('--rtl-only', is_flag=True, help='Leave out the DC netlist, for a small archive.')
def pack_cmd(kernel, design_hash, out, rtl_only):
    "Write one archive of a built design: its package and design.yaml"
    click.echo(package.pack(kernel, design_hash, out, rtl_only))


@app.command("unpack")
@click.argument('archive', type=click.Path(exists=True))
def unpack_cmd(archive):
    "Install an archive as a finished build that parents reuse"
    click.echo(package.unpack(archive))


def main():
    app()

if __name__ == "__main__":
    main()
