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


class NoResultsError(RuntimeError):
    """RFEM calculated but produced no results for some combinations.

    When every combination is missing, the usual cause is a missing add-on
    licence (RFEM then runs in demo mode, e.g. Multilayer Surfaces limited to
    two layered surfaces) rather than the case itself.
    """

    def __init__(self, text: str, missing: list[int], total: int):
        super().__init__(text)
        self.missing = missing
        self.all_missing = len(missing) == total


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
        # RFEM's error/warning table per case id, when the calculation
        # reported any (results are still used if RFEM produced them).
        self.messages: dict[str, str] = {}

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

    def _messages(self, model_id) -> str:
        """RFEM's 'Errors and Warnings' table as text ('' if unavailable)."""
        from dlubal.api import rfem

        try:
            table = self.app.get_result_table(
                table=rfem.results.ResultTable.ERRORS_AND_WARNINGS_TABLE,
                loading=None, model_id=model_id).data
        except Exception as exc:
            return f"(could not read RFEM's errors and warnings table: {exc})"
        if table is None or table.empty:
            return ""
        return table.to_string(index=False, max_colwidth=120)

    def _has_results(self, combination: int, model_id) -> bool:
        from dlubal.api import rfem

        answer = self.app.has_results(
            loading=rfem.ObjectId(no=combination,
                                  object_type=rfem.OBJECT_TYPE_LOAD_COMBINATION),
            model_id=model_id)
        return bool(getattr(answer, "value", answer))

    def _step(self, name: str, call, *args, **kwargs):
        """Run one RFEM request; errors say which step failed."""
        try:
            return call(*args, **kwargs)
        except Exception as exc:
            details = getattr(exc, "details", None)
            text = details() if callable(details) else str(exc)
            raise RuntimeError(f"while {name}: {text}") from exc

    def _note(self, case_id: str, text: str) -> None:
        old = self.messages.get(case_id)
        self.messages[case_id] = f"{old}\n{text}" if old else text

    def _close(self, case_id: str, model_id, saved_path: Path | None) -> None:
        """Close the case's model without saving; never touch other models.

        After a save to a new path ("Save As") RFEM may know the model by a
        new id, so fall back to finding it by the path it was saved to.
        """
        try:
            self.app.close_model(save_changes=False, model_id=model_id)
            return
        except Exception as first:
            error = first
        if saved_path is not None:
            try:
                wanted = str(saved_path).replace("/", "\\").lower()
                for info in self.app.get_model_list().model_info:
                    if info.path.replace("/", "\\").lower() == wanted:
                        from dlubal.api.common.model_id_pb2 import ModelId

                        self.app.close_model(save_changes=False,
                                             model_id=ModelId(guid=info.guid))
                        return
            except Exception as exc:
                error = exc
        details = getattr(error, "details", None)
        self._note(case_id, "Could not close the model in RFEM (close it by hand): "
                   + (details() if callable(details) else str(error)))

    def run_case(self, case: Case) -> Case:
        """Open a fresh copy of the template, model, solve and read results.

        Errors while saving or closing are recorded as warnings and never hide
        the outcome of the analysis itself.
        """
        from dlubal.api import rfem

        geom = build_case_geometry(case, self.config)
        objects = build_objects(geom, case, self.config)   # fail locally first
        specs = result_specs(self.config)

        app = self.app
        template = str(Path(self.config.template.model_path).resolve())
        model_id = self._step("opening the template", app.open_model, path=template)
        saved_path = None
        try:
            self._step("creating the model objects", app.create_object_list,
                       objects, model_id=model_id)
            outcome = self._step("calculating", app.calculate_all,
                                 skip_warnings=True, model_id=model_id)
            if outcome is not None and not outcome.succeeded:
                # RFEM also reports plain warnings this way. Keep going if the
                # combinations we need were solved; otherwise stop with its list.
                messages = self._messages(model_id)
                missing = [s.combination for s in specs
                           if not self._step(f"checking CO{s.combination} results",
                                             self._has_results, s.combination, model_id)]
                if missing:
                    raise NoResultsError(
                        f"RFEM calculation failed, no results for "
                        f"{', '.join(f'CO{n}' for n in missing)}. RFEM says: "
                        f"{outcome.message or outcome.data}"
                        + (f"\n{messages}" if messages else ""),
                        missing, len(specs))
                self._note(case.id, messages or (outcome.message or outcome.data))

            tables = {}
            for spec in specs:
                table_id = (
                    rfem.results.ResultTable.STATIC_ANALYSIS_SURFACES_BASIC_INTERNAL_FORCES_MESH_NODES_TABLE
                    if spec.kind == "moment" else
                    rfem.results.ResultTable.STATIC_ANALYSIS_SURFACES_GLOBAL_DEFORMATIONS_MESH_NODES_TABLE)
                tables[spec.combination] = self._step(
                    f"reading CO{spec.combination} results", app.get_result_table,
                    table=table_id,
                    loading=rfem.ObjectId(no=spec.combination,
                                          object_type=rfem.OBJECT_TYPE_LOAD_COMBINATION),
                    model_id=model_id).data

            apply_tables(case, tables, geom,
                         self.config)
        finally:
            # Saved even when the case failed, so it can be inspected; with
            # results, so opening it shows them.
            save_dir = self.config.rfem.save_models_dir
            if save_dir:
                try:
                    Path(save_dir).mkdir(parents=True, exist_ok=True)
                    target = Path(save_dir).resolve() / f"case_{case.id}.rf6"
                    app.save_model(model_id=model_id, path=str(target), results=True)
                    saved_path = target
                except Exception as exc:
                    details = getattr(exc, "details", None)
                    self._note(case.id, "Could not save the model: "
                               + (details() if callable(details) else str(exc)))
            # Never overwrite the template.
            self._close(case.id, model_id, saved_path)
        return case
