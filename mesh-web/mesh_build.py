#!/usr/bin/env python3
"""
Build merged I3S services from one or more SLPKs and clip them against
project boundaries using a node-based filter.
"""

from __future__ import annotations

import argparse
import copy
import gzip
import json
import math
import os
import shutil
import uuid
import warnings
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from osgeo import ogr, osr


DEFAULT_CONFIG_NAME = "mesh_jobs.json"
JSON_GZ_SUFFIX = ".json.gz"
SCENE_SERVER_VERSION = "1.7"


@dataclass(frozen=True, slots=True)
class Vec3:
    x: float
    y: float
    z: float

    def __add__(self, other: "Vec3") -> "Vec3":
        return Vec3(self.x + other.x, self.y + other.y, self.z + other.z)

    def __sub__(self, other: "Vec3") -> "Vec3":
        return Vec3(self.x - other.x, self.y - other.y, self.z - other.z)

    def __mul__(self, scalar: float) -> "Vec3":
        return Vec3(self.x * scalar, self.y * scalar, self.z * scalar)

    def __rmul__(self, scalar: float) -> "Vec3":
        return self * scalar


@dataclass(frozen=True, slots=True)
class Quaternion:
    x: float
    y: float
    z: float
    w: float


@dataclass(frozen=True, slots=True)
class Obb:
    center: Vec3
    extents: Vec3
    orientation: Quaternion


@dataclass(frozen=True, slots=True)
class ServicePaths:
    extract_dir: Path
    webroot_dir: Path
    viewer_source: Path
    debug_boundary_dir: Path | None
    debug_boundary_epsg: int | None


@dataclass(frozen=True, slots=True)
class JobConfig:
    name: str
    service_name: str
    title: str
    slpk_files: tuple[Path, ...]
    slpk_prefixes: tuple[str, ...]
    clip_shapefile: Path
    clip_layer: str | None
    layer_overrides: dict[str, Any]
    scene_overrides: dict[str, Any]


@dataclass(frozen=True, slots=True)
class NodeMeta:
    children: tuple[int, ...]
    parent_index: int | None
    obb: Obb
    has_mesh: bool


@dataclass(frozen=True, slots=True)
class ClipGeometry:
    geometry: ogr.Geometry
    envelope: tuple[float, float, float, float]
    spatial_reference: osr.SpatialReference | None


@dataclass(frozen=True, slots=True)
class PartSelection:
    source_name: str
    service_dir: Path
    layer: dict[str, Any]
    kept_ids: set[int]
    id_map: dict[int, int]
    source_node_count: int
    kept_node_count: int
    root_old_id: int
    root_new_id: int
    root_obb: Obb


class BuildError(RuntimeError):
    pass


class PageWriter:
    def __init__(self, nodepages_dir: Path, page_size: int) -> None:
        self.nodepages_dir = nodepages_dir
        self.page_size = page_size
        self.page0_nodes: list[dict[str, Any]] = []
        self.current_page_id: int | None = None
        self.current_nodes: list[dict[str, Any]] = []
        ensure_dir(nodepages_dir)

    def add_node(self, node: dict[str, Any]) -> None:
        page_id = int(node["index"]) // self.page_size
        if page_id == 0:
            self.page0_nodes.append(node)
            return

        if self.current_page_id is None:
            self.current_page_id = page_id

        if page_id != self.current_page_id:
            self._flush_current()
            self.current_page_id = page_id

        self.current_nodes.append(node)

    def finalize(self, root_node: dict[str, Any]) -> None:
        if self.current_nodes:
            self._flush_current()
        self._write_page(0, [root_node, *self.page0_nodes])

    def _flush_current(self) -> None:
        if self.current_page_id is None or not self.current_nodes:
            return
        self._write_page(self.current_page_id, self.current_nodes)
        self.current_nodes = []

    def _write_page(self, page_id: int, nodes: list[dict[str, Any]]) -> None:
        write_json_gz(self.nodepages_dir / f"{page_id}.json.gz", {"nodes": nodes})


class SpatialClipper:
    OUTSIDE = "outside"
    INSIDE = "inside"
    BORDER = "border"

    def __init__(self, clip_geometry: ClipGeometry) -> None:
        self.clip_geometry = clip_geometry.geometry
        self.min_x, self.min_y, self.max_x, self.max_y = clip_geometry.envelope

    def classify(self, obb: Obb) -> str:
        corners = get_obb_corners(obb)
        footprint = [(corner.x, corner.y) for corner in corners]
        min_x = min(point[0] for point in footprint)
        max_x = max(point[0] for point in footprint)
        min_y = min(point[1] for point in footprint)
        max_y = max(point[1] for point in footprint)

        if max_x < self.min_x or max_y < self.min_y or min_x > self.max_x or min_y > self.max_y:
            return self.OUTSIDE

        hull_geometry = make_xy_hull_geometry(footprint)
        if not self.clip_geometry.Intersects(hull_geometry):
            return self.OUTSIDE
        if self.clip_geometry.Contains(hull_geometry):
            return self.INSIDE
        return self.BORDER


def ensure_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


def read_json_gz(path: Path) -> dict[str, Any]:
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        return json.load(handle)


def write_json_gz(path: Path, payload: dict[str, Any]) -> None:
    ensure_dir(path.parent)
    with gzip.open(path, "wt", encoding="utf-8") as handle:
        json.dump(payload, handle, separators=(",", ":"))


def write_json(path: Path, payload: dict[str, Any]) -> None:
    ensure_dir(path.parent)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2)


def resolve_path(base_dir: Path, value: str | Path) -> Path:
    path = Path(value)
    if path.is_absolute():
        return path
    return (base_dir / path).resolve()


def sorted_unique_paths(paths: Iterable[Path]) -> tuple[Path, ...]:
    unique: dict[str, Path] = {}
    for path in paths:
        unique[str(path.resolve())] = path.resolve()
    return tuple(sorted(unique.values(), key=lambda item: item.name.lower()))


def resolve_slpk_files(job_cfg: dict[str, Any], base_dir: Path, default_slpk_dir: Path) -> tuple[tuple[Path, ...], tuple[str, ...]]:
    job_slpk_dir = resolve_path(base_dir, job_cfg.get("slpk_dir", default_slpk_dir))
    prefixes = tuple(job_cfg.get("slpk_prefixes", []))

    explicit_files = tuple(resolve_path(job_slpk_dir, item) for item in job_cfg.get("slpk_files", []))
    if explicit_files:
        return sorted_unique_paths(explicit_files), prefixes

    if not job_slpk_dir.exists():
        return tuple(), prefixes

    matched_files = [
        item
        for item in job_slpk_dir.iterdir()
        if item.is_file()
        and item.suffix.lower() == ".slpk"
        and any(item.name.lower().startswith(prefix.lower()) for prefix in prefixes)
    ]
    return sorted_unique_paths(matched_files), prefixes


def load_config(config_path: Path, requested_jobs: set[str] | None) -> tuple[ServicePaths, list[JobConfig]]:
    with config_path.open("r", encoding="utf-8") as handle:
        config = json.load(handle)

    base_dir = config_path.parent.resolve()
    paths_cfg = config.get("paths", {})
    slpk_dir = resolve_path(base_dir, paths_cfg.get("slpk_dir", "../slpk"))
    shapefile_dir = resolve_path(base_dir, paths_cfg.get("shapefile_dir", "../shp"))
    extract_dir = resolve_path(base_dir, paths_cfg.get("extract_dir", "../mesh-output/extracted"))
    webroot_dir = resolve_path(base_dir, paths_cfg.get("webroot_dir", "../mesh-output/webroot"))
    viewer_source = resolve_path(base_dir, paths_cfg.get("viewer_source", "run/viewer_index.html"))
    test_exports_cfg = config.get("test_exports", {})
    publish_clip_boundaries = bool(test_exports_cfg.get("publish_clip_boundaries", False))
    debug_boundary_dir = (
        resolve_path(base_dir, test_exports_cfg.get("boundary_output_dir", "../mesh-output/webroot/__debug/project-boundaries"))
        if publish_clip_boundaries
        else None
    )
    debug_boundary_epsg = int(test_exports_cfg.get("boundary_epsg", 4326)) if publish_clip_boundaries else None

    jobs: list[JobConfig] = []
    for job_cfg in config.get("jobs", []):
        if not job_cfg.get("enabled", True):
            continue

        job_name = job_cfg["name"]
        service_name = job_cfg.get("service_name", job_name)
        if requested_jobs and job_name not in requested_jobs and service_name not in requested_jobs:
            continue

        job_shapefile_dir = resolve_path(base_dir, job_cfg.get("shapefile_dir", shapefile_dir))
        slpk_files, slpk_prefixes = resolve_slpk_files(job_cfg, base_dir, slpk_dir)
        clip_shapefile = resolve_path(job_shapefile_dir, job_cfg["clip_shapefile"])
        title = job_cfg.get("title", service_name)
        jobs.append(
            JobConfig(
                name=job_name,
                service_name=service_name,
                title=title,
                slpk_files=slpk_files,
                slpk_prefixes=slpk_prefixes,
                clip_shapefile=clip_shapefile,
                clip_layer=job_cfg.get("clip_layer"),
                layer_overrides=job_cfg.get("layer_overrides", {}),
                scene_overrides=job_cfg.get("scene_overrides", {}),
            )
        )

    if requested_jobs and not jobs:
        raise BuildError(f"No matching jobs found in {config_path}")

    return (
        ServicePaths(
            extract_dir=extract_dir,
            webroot_dir=webroot_dir,
            viewer_source=viewer_source,
            debug_boundary_dir=debug_boundary_dir,
            debug_boundary_epsg=debug_boundary_epsg,
        ),
        jobs,
    )


def list_jobs(jobs: Iterable[JobConfig]) -> int:
    for job in jobs:
        prefixes = ", ".join(job.slpk_prefixes) if job.slpk_prefixes else "-"
        status = "ready" if job.slpk_files else "waiting"
        print(f"{job.name} -> {job.service_name} [{len(job.slpk_files)} SLPK | {status} | prefixes: {prefixes}]")
    return 0


def deep_copy_json(value: dict[str, Any]) -> dict[str, Any]:
    return copy.deepcopy(value)


def link_or_copy_file(source: Path, target: Path) -> None:
    ensure_dir(target.parent)
    try:
        os.link(source, target)
    except OSError:
        shutil.copy2(source, target)


def link_or_copy_tree(source: Path, target: Path) -> None:
    ensure_dir(target)
    for item in source.iterdir():
        child_target = target / item.name
        if item.is_dir():
            link_or_copy_tree(item, child_target)
        else:
            link_or_copy_file(item, child_target)


def move_existing_path_as_backup(path: Path, force: bool, label: str) -> None:
    if not path.exists():
        return
    if not force:
        raise BuildError(f"{label} already exists: {path}. Re-run with the matching force flag.")

    backup_path = path.with_name(f"{path.name}__backup_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}")
    if backup_path.exists():
        raise BuildError(f"Backup target already exists: {backup_path}")
    try:
        path.rename(backup_path)
    except PermissionError as exc:
        raise BuildError(
            f"{label} could not be moved to backup: {path} -> {backup_path}. "
            "Another process may still be using files in this service directory. "
            "Stop the dev server, close open viewers or Explorer windows, or re-run without --force-service "
            "if the existing service should be kept."
        ) from exc
    print(f"  backup: {backup_path}")


def extract_cache_dir(slpk_path: Path, extract_dir: Path, force: bool) -> Path:
    stat_info = slpk_path.stat()
    cache_root = extract_dir / slpk_path.stem
    cache_tag = f"{stat_info.st_size}_{stat_info.st_mtime_ns}"
    if force:
        cache_tag = f"{cache_tag}_rebuild_{uuid.uuid4().hex[:8]}"
    return cache_root / cache_tag


def extract_slpk(slpk_path: Path, extract_dir: Path, force: bool) -> Path:
    service_dir = extract_cache_dir(slpk_path, extract_dir, force)
    scene_server_dir = service_dir / "SceneServer"
    layer_dir = scene_server_dir / "layers" / "0"
    layer_json_path = scene_server_dir / "layers" / "0.json.gz"
    scene_json_path = service_dir / "SceneServer.json.gz"

    if layer_json_path.exists() and scene_json_path.exists():
        return service_dir

    if service_dir.exists():
        raise BuildError(f"Extract cache exists but is incomplete: {service_dir}")
    ensure_dir(layer_dir)

    print(f"  extract: {slpk_path.name}")
    with zipfile.ZipFile(slpk_path, "r") as archive:
        archive.extractall(layer_dir)

    original_layer_json = layer_dir / "3dSceneLayer.json.gz"
    if not original_layer_json.exists():
        raise BuildError(f"Missing 3dSceneLayer.json.gz after extracting {slpk_path}")

    shutil.copy2(original_layer_json, layer_json_path)
    layer_json = read_json_gz(layer_json_path)
    scene_json = make_scene_server_json(slpk_path.stem, layer_json, {})
    write_json_gz(scene_json_path, scene_json)
    return service_dir


def make_scene_server_json(service_name: str, layer_json: dict[str, Any], overrides: dict[str, Any]) -> dict[str, Any]:
    payload = {
        "serviceName": service_name,
        "serviceVersion": SCENE_SERVER_VERSION,
        "layers": [layer_json],
        "supportedBindings": ["REST"],
    }
    payload.update(overrides)
    return payload


def load_layer_json(service_dir: Path) -> dict[str, Any]:
    return read_json_gz(service_dir / "SceneServer" / "layers" / "0.json.gz")


def layer_signature(layer_json: dict[str, Any]) -> str:
    store = layer_json.get("store", {})
    signature = {
        "spatialReference": layer_json.get("spatialReference"),
        "nodePages": layer_json.get("nodePages"),
        "geometryDefinitions": layer_json.get("geometryDefinitions"),
        "textureSetDefinitions": layer_json.get("textureSetDefinitions"),
        "materialDefinitions": layer_json.get("materialDefinitions"),
        "heightModelInfo": layer_json.get("heightModelInfo"),
        "layerType": layer_json.get("layerType"),
        "store": {
            "defaultGeometrySchema": store.get("defaultGeometrySchema"),
            "indexCRS": store.get("indexCRS"),
            "lodModel": store.get("lodModel"),
            "lodType": store.get("lodType"),
            "normalReferenceFrame": store.get("normalReferenceFrame"),
            "profile": store.get("profile"),
            "resourcePattern": store.get("resourcePattern"),
            "textureEncoding": store.get("textureEncoding"),
            "vertexCRS": store.get("vertexCRS"),
            "version": store.get("version"),
        },
    }
    return json.dumps(signature, sort_keys=True)


def load_target_spatial_reference(layer_json: dict[str, Any]) -> osr.SpatialReference | None:
    sr_json = layer_json.get("spatialReference")
    if not sr_json:
        return None

    spatial_reference = osr.SpatialReference()
    wkid = sr_json.get("latestWkid") or sr_json.get("wkid")
    if wkid:
        spatial_reference.ImportFromEPSG(int(wkid))
        return spatial_reference
    return None


def load_clip_geometry(shapefile_path: Path, layer_name: str | None, target_sr: osr.SpatialReference | None) -> ClipGeometry:
    datasource = ogr.Open(str(shapefile_path))
    if datasource is None:
        raise BuildError(f"Could not open clip shapefile: {shapefile_path}")

    layer = datasource.GetLayerByName(layer_name) if layer_name else datasource.GetLayer(0)
    if layer is None:
        raise BuildError(f"Could not open layer '{layer_name}' from {shapefile_path}")

    source_sr = layer.GetSpatialRef()
    union_geometry: ogr.Geometry | None = None
    layer.ResetReading()
    feature = layer.GetNextFeature()
    while feature is not None:
        geometry_ref = feature.GetGeometryRef()
        if geometry_ref is not None:
            geometry = geometry_ref.Clone()
            if hasattr(geometry, "MakeValid") and not geometry.IsValid():
                geometry = geometry.MakeValid()
            if union_geometry is None:
                union_geometry = geometry
            else:
                union_geometry = union_geometry.Union(geometry)
        feature = layer.GetNextFeature()

    if union_geometry is None:
        raise BuildError(f"No geometry found in clip shapefile: {shapefile_path}")

    if target_sr is not None and source_sr is not None and not bool(source_sr.IsSame(target_sr)):
        transformer = osr.CoordinateTransformation(source_sr, target_sr)
        union_geometry = union_geometry.Clone()
        union_geometry.Transform(transformer)
        clip_sr = target_sr.Clone()
    else:
        clip_sr = source_sr.Clone() if source_sr is not None else None

    envelope = union_geometry.GetEnvelope()
    return ClipGeometry(
        geometry=union_geometry,
        envelope=(envelope[0], envelope[2], envelope[1], envelope[3]),
        spatial_reference=clip_sr,
    )


def spatial_reference_from_epsg(epsg: int) -> osr.SpatialReference:
    spatial_reference = osr.SpatialReference()
    spatial_reference.ImportFromEPSG(epsg)
    return spatial_reference


def export_debug_boundary(job: JobConfig, paths: ServicePaths) -> None:
    if paths.debug_boundary_dir is None or paths.debug_boundary_epsg is None:
        return

    target_sr = spatial_reference_from_epsg(paths.debug_boundary_epsg)
    clip_geometry = load_clip_geometry(job.clip_shapefile, job.clip_layer, target_sr)
    geometry_json = json.loads(clip_geometry.geometry.ExportToJson())
    payload = {
        "type": "FeatureCollection",
        "name": job.service_name,
        "features": [
            {
                "type": "Feature",
                "properties": {
                    "job": job.name,
                    "service_name": job.service_name,
                    "title": job.title,
                    "source_shapefile": str(job.clip_shapefile),
                },
                "geometry": geometry_json,
            }
        ],
    }
    ensure_dir(paths.debug_boundary_dir)
    write_json(paths.debug_boundary_dir / f"{job.service_name}.geojson", payload)


def export_debug_boundaries_index(jobs: Iterable[JobConfig], paths: ServicePaths) -> None:
    if paths.debug_boundary_dir is None:
        return

    ensure_dir(paths.debug_boundary_dir)
    items = []
    for job in jobs:
        items.append(
            {
                "job": job.name,
                "service_name": job.service_name,
                "title": job.title,
                "boundary_url": f"/__debug/project-boundaries/{job.service_name}.geojson",
                "clip_shapefile": str(job.clip_shapefile),
                "slpk_count": len(job.slpk_files),
            }
        )
    write_json(paths.debug_boundary_dir / "index.json", {"items": items})


def iter_nodepage_paths(nodepages_dir: Path) -> list[Path]:
    return sorted(nodepages_dir.glob(f"*{JSON_GZ_SUFFIX}"), key=lambda path: int(path.name[:-len(JSON_GZ_SUFFIX)]))


def parse_obb(obb_json: dict[str, Any]) -> Obb:
    center = obb_json["center"]
    half_size = obb_json["halfSize"]
    quaternion = obb_json["quaternion"]
    return Obb(
        center=Vec3(float(center[0]), float(center[1]), float(center[2])),
        extents=Vec3(float(half_size[0]), float(half_size[1]), float(half_size[2])),
        orientation=Quaternion(
            float(quaternion[0]),
            float(quaternion[1]),
            float(quaternion[2]),
            float(quaternion[3]),
        ),
    )


def dot(left: Vec3, right: Vec3) -> float:
    return left.x * right.x + left.y * right.y + left.z * right.z


def cross(left: Vec3, right: Vec3) -> Vec3:
    return Vec3(
        left.y * right.z - left.z * right.y,
        left.z * right.x - left.x * right.z,
        left.x * right.y - left.y * right.x,
    )


def rotate_vector(vector: Vec3, quaternion: Quaternion) -> Vec3:
    axis = Vec3(quaternion.x, quaternion.y, quaternion.z)
    scalar = quaternion.w
    return ((2.0 * dot(axis, vector)) * axis) + ((scalar * scalar - dot(axis, axis)) * vector) + ((2.0 * scalar) * cross(axis, vector))


def get_obb_corners(obb: Obb) -> list[Vec3]:
    ex = obb.extents.x
    ey = obb.extents.y
    ez = obb.extents.z
    offsets = [
        Vec3(-ex, -ey, ez),
        Vec3(ex, -ey, ez),
        Vec3(ex, ey, ez),
        Vec3(-ex, ey, ez),
        Vec3(-ex, -ey, -ez),
        Vec3(ex, -ey, -ez),
        Vec3(ex, ey, -ez),
        Vec3(-ex, ey, -ez),
    ]
    return [obb.center + rotate_vector(offset, obb.orientation) for offset in offsets]


def convex_hull_xy(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
    unique_points = sorted(set(points))
    if len(unique_points) <= 1:
        return unique_points

    def cross_xy(origin: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
        return (a[0] - origin[0]) * (b[1] - origin[1]) - (a[1] - origin[1]) * (b[0] - origin[0])

    lower: list[tuple[float, float]] = []
    for point in unique_points:
        while len(lower) >= 2 and cross_xy(lower[-2], lower[-1], point) <= 0:
            lower.pop()
        lower.append(point)

    upper: list[tuple[float, float]] = []
    for point in reversed(unique_points):
        while len(upper) >= 2 and cross_xy(upper[-2], upper[-1], point) <= 0:
            upper.pop()
        upper.append(point)

    return lower[:-1] + upper[:-1]


def make_xy_hull_geometry(points: list[tuple[float, float]]) -> ogr.Geometry:
    hull = convex_hull_xy(points)
    if len(hull) == 1:
        geometry = ogr.Geometry(ogr.wkbPoint)
        geometry.AddPoint(hull[0][0], hull[0][1])
        return geometry
    if len(hull) == 2:
        geometry = ogr.Geometry(ogr.wkbLineString)
        geometry.AddPoint(hull[0][0], hull[0][1])
        geometry.AddPoint(hull[1][0], hull[1][1])
        return geometry

    ring = ogr.Geometry(ogr.wkbLinearRing)
    for x_coord, y_coord in hull:
        ring.AddPoint(x_coord, y_coord)
    ring.AddPoint(hull[0][0], hull[0][1])
    polygon = ogr.Geometry(ogr.wkbPolygon)
    polygon.AddGeometry(ring)
    return polygon


def load_node_catalog(nodepages_dir: Path) -> dict[int, NodeMeta]:
    catalog: dict[int, NodeMeta] = {}
    for nodepage_path in iter_nodepage_paths(nodepages_dir):
        nodepage_json = read_json_gz(nodepage_path)
        for node in nodepage_json.get("nodes", []):
            index = int(node["index"])
            children = tuple(int(child) for child in (node.get("children") or []))
            parent_index = node.get("parentIndex")
            catalog[index] = NodeMeta(
                children=children,
                parent_index=int(parent_index) if parent_index is not None else None,
                obb=parse_obb(node["obb"]),
                has_mesh=bool(node.get("mesh")),
            )
    if 0 not in catalog:
        raise BuildError(f"Node catalog is missing root node in {nodepages_dir}")
    return catalog


def mark_subtree(node_id: int, catalog: dict[int, NodeMeta], kept_ids: set[int]) -> None:
    stack = [node_id]
    while stack:
        current_id = stack.pop()
        if current_id in kept_ids:
            continue
        kept_ids.add(current_id)
        stack.extend(catalog[current_id].children)


def select_kept_nodes(catalog: dict[int, NodeMeta], clipper: SpatialClipper) -> set[int]:
    kept_ids: set[int] = set()

    def visit(node_id: int) -> bool:
        metadata = catalog[node_id]
        relation = clipper.classify(metadata.obb)
        if relation == SpatialClipper.OUTSIDE:
            return False
        if relation == SpatialClipper.INSIDE:
            mark_subtree(node_id, catalog, kept_ids)
            return True

        keep_current = metadata.has_mesh
        for child_id in metadata.children:
            if visit(child_id):
                keep_current = True

        if keep_current:
            kept_ids.add(node_id)
            return True
        return False

    visit(0)
    return kept_ids


def build_id_map(kept_ids: set[int], first_new_id: int) -> tuple[dict[int, int], int]:
    id_map: dict[int, int] = {}
    next_id = first_new_id
    for old_id in sorted(kept_ids):
        id_map[old_id] = next_id
        next_id += 1
    return id_map, next_id


def prepare_output_service(service_dir: Path, force_service: bool) -> tuple[Path, Path, Path]:
    move_existing_path_as_backup(service_dir, force_service, "Target service")
    nodepages_dir = service_dir / "SceneServer" / "layers" / "0" / "nodepages"
    nodes_dir = service_dir / "SceneServer" / "layers" / "0" / "nodes"
    layer_dir = service_dir / "SceneServer" / "layers"
    ensure_dir(nodepages_dir)
    ensure_dir(nodes_dir)
    ensure_dir(layer_dir)
    return layer_dir, nodepages_dir, nodes_dir


def update_mesh_resource(mesh: dict[str, Any], key: str, resource_id: int) -> None:
    block = mesh.get(key)
    if not block:
        return
    block["resource"] = resource_id


def update_node_json(node_json: dict[str, Any], id_map: dict[int, int]) -> dict[str, Any]:
    updated = deep_copy_json(node_json)
    old_id = int(node_json["index"])
    new_id = id_map[old_id]
    updated["index"] = new_id

    old_children = node_json.get("children") or []
    new_children = [id_map[child_id] for child_id in old_children if child_id in id_map]
    if "children" in updated:
        updated["children"] = new_children or None

    old_parent = node_json.get("parentIndex")
    if old_parent is None:
        updated["parentIndex"] = 0
    else:
        updated["parentIndex"] = id_map[int(old_parent)]

    mesh = updated.get("mesh")
    if mesh:
        update_mesh_resource(mesh, "geometry", new_id)
        update_mesh_resource(mesh, "material", new_id)
        update_mesh_resource(mesh, "attribute", new_id)

    return updated


def emit_part(selection: PartSelection, page_writer: PageWriter, output_nodes_dir: Path) -> None:
    nodepages_dir = selection.service_dir / "SceneServer" / "layers" / "0" / "nodepages"
    source_nodes_dir = selection.service_dir / "SceneServer" / "layers" / "0" / "nodes"

    for nodepage_path in iter_nodepage_paths(nodepages_dir):
        nodepage_json = read_json_gz(nodepage_path)
        for node_json in sorted(nodepage_json.get("nodes", []), key=lambda item: int(item["index"])):
            old_id = int(node_json["index"])
            if old_id not in selection.id_map:
                continue

            updated_node = update_node_json(node_json, selection.id_map)
            page_writer.add_node(updated_node)

            source_node_dir = source_nodes_dir / str(old_id)
            if source_node_dir.exists():
                link_or_copy_tree(source_node_dir, output_nodes_dir / str(updated_node["index"]))


def merge_obb_bounds(obbs: Iterable[Obb]) -> tuple[Obb, tuple[Vec3, Vec3]]:
    min_x = math.inf
    min_y = math.inf
    min_z = math.inf
    max_x = -math.inf
    max_y = -math.inf
    max_z = -math.inf
    seen = False

    for obb in obbs:
        seen = True
        for corner in get_obb_corners(obb):
            min_x = min(min_x, corner.x)
            min_y = min(min_y, corner.y)
            min_z = min(min_z, corner.z)
            max_x = max(max_x, corner.x)
            max_y = max(max_y, corner.y)
            max_z = max(max_z, corner.z)

    if not seen:
        raise BuildError("No OBBs available to merge")

    bounds_min = Vec3(min_x, min_y, min_z)
    bounds_max = Vec3(max_x, max_y, max_z)
    merged_obb = Obb(
        center=Vec3((min_x + max_x) / 2.0, (min_y + max_y) / 2.0, (min_z + max_z) / 2.0),
        extents=Vec3((max_x - min_x) / 2.0, (max_y - min_y) / 2.0, (max_z - min_z) / 2.0),
        orientation=Quaternion(0.0, 0.0, 0.0, 1.0),
    )
    return merged_obb, (bounds_min, bounds_max)


def make_root_node(root_obb: Obb, root_children: list[int]) -> dict[str, Any]:
    return {
        "index": 0,
        "lodThreshold": 0.0,
        "obb": {
            "center": [root_obb.center.x, root_obb.center.y, root_obb.center.z],
            "halfSize": [root_obb.extents.x, root_obb.extents.y, root_obb.extents.z],
            "quaternion": [
                root_obb.orientation.x,
                root_obb.orientation.y,
                root_obb.orientation.z,
                root_obb.orientation.w,
            ],
        },
        "children": root_children or None,
    }


def build_output_layer(
    base_layer: dict[str, Any],
    job: JobConfig,
    clip_geometry: ClipGeometry,
    z_bounds: tuple[float, float],
) -> dict[str, Any]:
    layer = deep_copy_json(base_layer)
    layer["name"] = job.title
    layer["href"] = "./layers/0"
    layer["nodePages"]["rootIndex"] = 0
    layer.setdefault("store", {})
    layer["store"]["extent"] = [
        clip_geometry.envelope[0],
        clip_geometry.envelope[1],
        clip_geometry.envelope[2],
        clip_geometry.envelope[3],
    ]
    layer["store"]["id"] = str(uuid.uuid4())
    layer["fullExtent"] = {
        "xmin": clip_geometry.envelope[0],
        "ymin": clip_geometry.envelope[1],
        "zmin": z_bounds[0],
        "xmax": clip_geometry.envelope[2],
        "ymax": clip_geometry.envelope[3],
        "zmax": z_bounds[1],
        "spatialReference": layer.get("spatialReference"),
    }

    for key, value in job.layer_overrides.items():
        layer[key] = value

    return layer


def sync_viewer(webroot_dir: Path, viewer_source: Path) -> None:
    if not viewer_source.exists():
        raise BuildError(f"Viewer source is missing: {viewer_source}")
    target = webroot_dir / "viewer" / "index.html"
    ensure_dir(target.parent)
    shutil.copy2(viewer_source, target)


def write_viewer_services_index(webroot_dir: Path, jobs: Iterable[JobConfig], debug_boundary_dir: Path | None) -> None:
    services_by_name = {job.service_name: job for job in jobs}
    items: list[dict[str, Any]] = []

    if webroot_dir.exists():
        for service_dir in sorted(webroot_dir.iterdir(), key=lambda item: item.name.lower()):
            if not service_dir.is_dir():
                continue
            if service_dir.name in {"viewer", "__debug"} or "__backup_" in service_dir.name:
                continue
            if not (service_dir / "SceneServer.json.gz").exists():
                continue

            job = services_by_name.get(service_dir.name)
            title = job.title if job else service_dir.name
            boundary_url = None
            if debug_boundary_dir is not None:
                boundary_file = debug_boundary_dir / f"{service_dir.name}.geojson"
                if boundary_file.exists():
                    boundary_url = f"/__debug/project-boundaries/{service_dir.name}.geojson"

            items.append(
                {
                    "service_name": service_dir.name,
                    "title": title,
                    "scene_server_url": f"/{service_dir.name}/SceneServer",
                    "layer_url": f"/{service_dir.name}/SceneServer/layers/0",
                    "boundary_url": boundary_url,
                }
            )

    write_json(webroot_dir / "viewer" / "services.json", {"items": items})


def write_build_summary(service_dir: Path, summary: dict[str, Any]) -> None:
    write_json(service_dir / "build_summary.json", summary)


def service_exists(service_dir: Path) -> bool:
    return (service_dir / "SceneServer.json.gz").exists()


def build_part_selection(
    source_name: str,
    service_dir: Path,
    clipper: SpatialClipper,
    first_new_id: int,
) -> tuple[PartSelection | None, int, int]:
    nodepages_dir = service_dir / "SceneServer" / "layers" / "0" / "nodepages"
    layer_json = load_layer_json(service_dir)
    catalog = load_node_catalog(nodepages_dir)
    kept_ids = select_kept_nodes(catalog, clipper)
    if not kept_ids:
        return None, first_new_id, len(catalog)

    id_map, next_new_id = build_id_map(kept_ids, first_new_id)
    root_old_id = 0
    return (
        PartSelection(
            source_name=source_name,
            service_dir=service_dir,
            layer=layer_json,
            kept_ids=kept_ids,
            id_map=id_map,
            source_node_count=len(catalog),
            kept_node_count=len(kept_ids),
            root_old_id=root_old_id,
            root_new_id=id_map[root_old_id],
            root_obb=catalog[root_old_id].obb,
        ),
        next_new_id,
        len(catalog),
    )


def build_job(job: JobConfig, paths: ServicePaths, force_extract: bool, force_service: bool) -> bool:
    service_dir = paths.webroot_dir / job.service_name

    if not job.slpk_files:
        prefixes = ", ".join(job.slpk_prefixes) if job.slpk_prefixes else "-"
        print(f"[job] {job.name} -> {job.service_name}")
        print(f"  skip: no matching SLPKs found for prefixes: {prefixes}")
        return False

    if service_exists(service_dir) and not force_service:
        print(f"[job] {job.name} -> {job.service_name}")
        print(f"  skip: existing service already present at {service_dir}")
        return False

    ensure_dir(paths.extract_dir)
    ensure_dir(paths.webroot_dir)

    print(f"[job] {job.name} -> {job.service_name}")
    extracted_services: list[tuple[str, Path]] = []
    base_layer: dict[str, Any] | None = None
    expected_signature: str | None = None

    for slpk_path in job.slpk_files:
        if not slpk_path.exists():
            raise BuildError(f"Missing SLPK: {slpk_path}")
        service_dir = extract_slpk(slpk_path, paths.extract_dir, force_extract)
        extracted_services.append((slpk_path.stem, service_dir))

        layer_json = load_layer_json(service_dir)
        signature = layer_signature(layer_json)
        if expected_signature is None:
            expected_signature = signature
            base_layer = layer_json
        elif signature != expected_signature:
            raise BuildError(f"Layer mismatch detected in {service_dir}")

    if base_layer is None:
        raise BuildError(f"Job {job.name} did not produce a base layer")

    clip_geometry = load_clip_geometry(job.clip_shapefile, job.clip_layer, load_target_spatial_reference(base_layer))
    clipper = SpatialClipper(clip_geometry)

    layer_dir, nodepages_dir, output_nodes_dir = prepare_output_service(service_dir, force_service)
    page_writer = PageWriter(nodepages_dir, int(base_layer["nodePages"]["nodesPerPage"]))

    next_new_id = 1
    root_children: list[int] = []
    kept_root_obbs: list[Obb] = []
    part_summaries: list[dict[str, Any]] = []

    for source_name, extracted_service in extracted_services:
        selection, next_new_id, source_node_count = build_part_selection(source_name, extracted_service, clipper, next_new_id)
        if selection is None:
            part_summaries.append(
                {
                    "source": source_name,
                    "source_nodes": source_node_count,
                    "kept_nodes": 0,
                    "kept_ratio": 0.0,
                    "included": False,
                }
            )
            print(f"  clip: {source_name} -> no intersecting nodes")
            continue

        emit_part(selection, page_writer, output_nodes_dir)
        root_children.append(selection.root_new_id)
        kept_root_obbs.append(selection.root_obb)
        part_summaries.append(
            {
                "source": source_name,
                "source_nodes": selection.source_node_count,
                "kept_nodes": selection.kept_node_count,
                "kept_ratio": round(selection.kept_node_count / selection.source_node_count, 6),
                "included": True,
            }
        )
        print(f"  clip: {source_name} -> kept {selection.kept_node_count} / {selection.source_node_count} nodes")

    if not root_children:
        raise BuildError(f"Job {job.name} produced no intersecting nodes")

    merged_root_obb, bounds = merge_obb_bounds(kept_root_obbs)
    page_writer.finalize(make_root_node(merged_root_obb, root_children))

    output_layer = build_output_layer(base_layer, job, clip_geometry, (bounds[0].z, bounds[1].z))
    write_json_gz(layer_dir / "0.json.gz", output_layer)
    write_json_gz(service_dir / "SceneServer.json.gz", make_scene_server_json(job.service_name, output_layer, job.scene_overrides))

    total_source_nodes = sum(item["source_nodes"] for item in part_summaries)
    total_kept_nodes = sum(item["kept_nodes"] for item in part_summaries)
    write_build_summary(
        service_dir,
        {
            "job": job.name,
            "service_name": job.service_name,
            "title": job.title,
            "clip_shapefile": str(job.clip_shapefile),
            "clip_layer": job.clip_layer,
            "created_utc": datetime.now(timezone.utc).isoformat(),
            "source_slpks": [str(path) for path in job.slpk_files],
            "source_nodes": total_source_nodes,
            "kept_nodes": total_kept_nodes,
            "kept_ratio": round(total_kept_nodes / total_source_nodes, 6) if total_source_nodes else 0.0,
            "parts": part_summaries,
            "service_dir": str(service_dir),
        },
    )
    print(f"  output: {service_dir}")
    return True


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build merged, node-clipped I3S services from SLPK inputs.")
    parser.add_argument(
        "--config",
        default=str(Path(__file__).with_name(DEFAULT_CONFIG_NAME)),
        help="Path to the mesh job configuration JSON.",
    )
    parser.add_argument(
        "--job",
        action="append",
        dest="jobs",
        help="Job name or service name to build. Can be supplied multiple times.",
    )
    parser.add_argument(
        "--list-jobs",
        action="store_true",
        help="List configured jobs and exit.",
    )
    parser.add_argument(
        "--force-extract",
        action="store_true",
        help="Rebuild cached extracted services if they already exist.",
    )
    parser.add_argument(
        "--force-service",
        action="store_true",
        help="Replace an existing published service directory.",
    )
    return parser.parse_args()


def main() -> int:
    warnings.filterwarnings("ignore", category=FutureWarning, module="osgeo")
    args = parse_args()
    config_path = Path(args.config).resolve()
    requested_jobs = set(args.jobs) if args.jobs else None
    paths, jobs = load_config(config_path, requested_jobs)

    if args.list_jobs:
        return list_jobs(jobs)

    sync_viewer(paths.webroot_dir, paths.viewer_source)
    export_debug_boundaries_index(jobs, paths)
    for job in jobs:
        export_debug_boundary(job, paths)
    write_viewer_services_index(paths.webroot_dir, jobs, paths.debug_boundary_dir)

    built_jobs = 0
    for job in jobs:
        if build_job(job, paths, args.force_extract, args.force_service):
            built_jobs += 1
        write_viewer_services_index(paths.webroot_dir, jobs, paths.debug_boundary_dir)

    print(f"[jobs] built {built_jobs} of {len(jobs)} configured jobs")
    print(f"[webroot] {paths.webroot_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
