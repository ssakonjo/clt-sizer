"""Build, solve and read back one case in RFEM 6 through the Dlubal gRPC API.

Per case the API is called about nine times: open template, create all
objects in one request, calculate, four result tables, (save), close.
"""

from __future__ import annotations

from pathlib import Path

from .cases import Case
from .config import Config
from .geometry import PanelGeometry, build_case_geometry, order_surface_lines
from .results import apply_tables, result_specs


def build_objects(geom: PanelGeometry, case: Case, config: Config) -> list:
    """SDK objects for one case. Built locally: no RFEM request is made."""
    from dlubal.api import rfem

    t = config.template
    objects = []
    for no, (x, y) in enumerate(geom.nodes, 1):
        kwargs = dict(no=no, coordinate_1=x, coordinate_2=y, coordinate_3=0.0)
        if t.mesh_refinement_no is not None:
            kwargs["mesh_refinement"] = t.mesh_refinement_no
        objects.append(rfem.structure_core.Node(**kwargs))

    for no, (n1, n2) in enumerate(geom.lines, 1):
        objects.append(rfem.structure_core.Line(no=no, definition_nodes=[n1, n2]))

    for surface in geom.surfaces:
        kwargs = dict(
            no=surface["no"], geometry="GEOMETRY_PLANE", type="TYPE_STANDARD",
            boundary_lines=order_surface_lines(surface["boundary_lines"], geom.lines),
            # The template's multilayer thickness carries the CLT material.
            thickness=surface["thickness"])
        if surface["support"] is not None:
            kwargs["support"] = surface["support"]
        objects.append(rfem.structure_core.Surface(**kwargs))

    all_surfaces = [s["no"] for s in geom.surfaces]
    for no, (load_case, kpa) in enumerate(
            ((t.sdl_load_case, case.sdl_kpa), (t.live_load_case, case.live_kpa)), 1):
        objects.append(rfem.loads.SurfaceLoad(
            no=no, load_case=load_case, surfaces=all_surfaces,
            load_type="LOAD_TYPE_FORCE",
            load_distribution="LOAD_DISTRIBUTION_UNIFORM",
            load_direction="LOAD_DIRECTION_GLOBAL_Z_OR_USER_DEFINED_W_TRUE_LENGTH",
            uniform_magnitude=1000.0 * kpa))
    return objects


class RfemRunner:
    """Holds one connection to RFEM for a batch of cases.

    Usage:
        with RfemRunner(config) as runner:
            runner.run_case(case)
    """

    def __init__(self, config: Config):
        self.config = config
        self.app = None

    def __enter__(self):
        from dlubal.api import rfem

        template = Path(self.config.template.model_path)
        if not template.is_file():
            raise FileNotFoundError(f"RFEM template model not found: {template}")
        r = self.config.rfem
        kwargs = dict(url=r.url, port=r.port)
        if r.api_key_name:
            kwargs["api_key_name"] = r.api_key_name
        self.app = rfem.Application(**kwargs)
        return self

    def __exit__(self, *exc):
        if self.app is not None:
            try:
                self.app.close_connection()
            finally:
                self.app = None

    def run_case(self, case: Case) -> Case:
        """Open a fresh copy of the template, model, solve and read results."""
        from dlubal.api import rfem

        geom = build_case_geometry(case, self.config)
        objects = build_objects(geom, case, self.config)   # fail locally first

        app = self.app
        model_id = app.open_model(path=str(Path(self.config.template.model_path).resolve()))
        try:
            app.create_object_list(objects, model_id=model_id)
            outcome = app.calculate_all(skip_warnings=True, model_id=model_id)
            if outcome is not None and not outcome.succeeded:
                raise RuntimeError(f"Case {case.id}: RFEM calculation failed: "
                                   f"{outcome.message or outcome.data}")

            tables = {}
            for spec in result_specs(self.config):
                table_id = (
                    rfem.results.ResultTable.STATIC_ANALYSIS_SURFACES_BASIC_INTERNAL_FORCES_MESH_NODES_TABLE
                    if spec.kind == "moment" else
                    rfem.results.ResultTable.STATIC_ANALYSIS_SURFACES_GLOBAL_DEFORMATIONS_MESH_NODES_TABLE)
                tables[spec.combination] = app.get_result_table(
                    table=table_id,
                    loading=rfem.ObjectId(no=spec.combination,
                                          object_type=rfem.OBJECT_TYPE_LOAD_COMBINATION),
                    model_id=model_id).data

            apply_tables(case, tables, geom.ambient_surfaces, geom.fire_surfaces,
                         self.config)

            save_dir = self.config.rfem.save_models_dir
            if save_dir:
                Path(save_dir).mkdir(parents=True, exist_ok=True)
                target = Path(save_dir).resolve() / f"case_{case.id}.rf6"
                app.save_model(model_id=model_id, path=str(target))
        finally:
            # Never overwrite the template.
            app.close_model(save_changes=False, model_id=model_id)
        return case
