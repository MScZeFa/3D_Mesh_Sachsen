#!/usr/bin/env python3

from mesh_build import main as _mesh_build_main

if __name__ == "__main__":
  raise SystemExit(_mesh_build_main())

'''

from dataclasses import dataclass
from genericpath import exists
import math
import os
import argparse
import sys
import gzip
import json
import shutil
import errno
import time
import glob
import zipfile

from pathlib import Path

class Vec3:
  x = 0.0
  y = 0.0
  z = 0.0
  def __init__(self, x = 0.0, y = 0.0, z = 0.0):
    self.x = x
    self.y = y
    self.z = z

  def __str__(self):
    return "[" + str(self.x) + ", " + str(self.y) + ", " + str(self.z) + "]"
  
  def __mul__(self, other):
    return Vec3(self.x * other, self.y * other, self.z * other)
  
  def __rmul__(self, other):
    return self * other
  
  def __add__(self, other):
    return Vec3(self.x + other.x, self.y + other.y, self.z + other.z)
  
  def __sub__(self, other):
    return Vec3(self.x - other.x, self.y - other.y, self.z - other.z)
  
  def __getitem__(self, key):
    if key == 0:
      return self.x
    elif key == 1:
      return self.y
    elif key == 2:
      return self.z
    else:
      raise RuntimeError("key is outside domain of Vec3")
  
  def __setitem__(self, key, value):
    if key == 0:
      self.x = value
    elif key == 1:
      self.y = value
    elif key == 2:
      self.z = value
    else:
      raise RuntimeError("key is outside domain of Vec3")

def min_vec3(a:Vec3, b:Vec3):
  return Vec3(min(a.x, b.x), min(a.y, b.y), min(a.z, b.z))

def max_vec3(a:Vec3, b:Vec3):
  return Vec3(max(a.x, b.x), max(a.y, b.y), max(a.z, b.z))

def length_sqr(vec:Vec3):
  return vec.x * vec.x + vec.y * vec.y + vec.z * vec.z
  
def distance_sqr(p1:Vec3, p2:Vec3):
    return length_sqr((p2 - p1))

def dot(u:Vec3, v:Vec3):
    return u.x * v.x + u.y * v.y + u.z * v.z

def cross(u:Vec3, v:Vec3):
    out = Vec3()
    out.x = u.y*v.z-u.z*v.y
    out.y = u.z*v.x-u.x*v.z
    out.z = u.x*v.y-u.y*v.x
    return out

@dataclass
class Quaternion:
  x=0.0
  y=0.0
  z=0.0
  w=1.0
  def __init__(self, x=0.0, y=0.0, z=0.0, w=0.0):
    self.x = x
    self.y = y
    self.z = z
    self.w = w

class Mat4d:
  def __init__(self):
    self._data = [[0.0] * 4 for _ in range(4)]

  def __setattr__(self, name, value):
    if name.startswith('_') and len(name) == 3:
        row = int(name[1]) - 1
        col = int(name[2]) - 1
        self._data[row][col] = value
    else:
        super().__setattr__(name, value)
        
  def __setitem__(self, row, value):
    if row < 4:
      self.data[row] = value
    elif row >= 4:
      raise RuntimeError("row outside domain of Mat4d")
    else:
      raise RuntimeError("column outside domain of Mat4d")
    
  def __getitem__(self, row):
    if row < 4:
      return self._data[row]
    elif row >= 4:
      raise RuntimeError("row outside domain of Mat4d")
    else:
      raise RuntimeError("column outside domain of Mat4d")  

@dataclass
class Obb:
  center = Vec3() # double
  extents = Vec3() # float
  orientation = Quaternion() # float

  def __init__(self, c=Vec3(), hs=Vec3(), q=Quaternion()):
    center = c
    extents = hs
    orientation = q  
  
def to_obb(obb_jo:dict):
  obb = Obb()
  center = obb_jo.get("center")
  obb.center = Vec3(center[0], center[1], center[2])
  extents = obb_jo.get("halfSize")
  obb.extents = Vec3(extents[0], extents[1], extents[2])
  orientation = obb_jo.get("quaternion")
  obb.orientation = Quaternion(orientation[0], orientation[1], orientation[2], orientation[3])
  return obb
  
def rotate_by_quaternion(v:Vec3, q:Quaternion):
  # Extract the vector part of the quaternion
  u = Vec3(q.x, q.y, q.z)
  # Extract the scalar part of the quaternion
  s = q.w
  # Do the math
  return (2.0 * dot(u, v)) * u \
    + (s * s - dot(u, u)) * v \
    + (2.0 * s) * cross(u, v)

def extend_obb(origin:Vec3, points:list, obb:Obb, obb_axis:Vec3):
  min_proj = Vec3(math.inf, math.inf, math.inf)
  max_proj = Vec3(-math.inf, -math.inf, -math.inf)
  
  for pt in points:
    for axis in range(0, 3):
      proj = dot(obb_axis[axis], (pt - origin))
      if proj < min_proj[axis]:
        min_proj[axis] = proj
      if proj > max_proj[axis]:
        max_proj[axis] = proj
        
  # calculate OBB center and extents
  obb.center = origin + 0.5 *((min_proj.x + max_proj.x) * obb_axis[0] + (min_proj.y + max_proj.y) * obb_axis[1] + (min_proj.z + max_proj.z) * obb_axis[2])
  obb.extents = 0.5 * Vec3(max_proj.x - min_proj.x, max_proj.y - min_proj.y, max_proj.z - min_proj.z)

# corner order is (--+)(+-+)(+++)(-++)(---)(+--)(++-)(-+-)
def get_corners(obb:Obb):
  ext_neg = [-obb.extents.x, -obb.extents.y ]
  delta0 = rotate_by_quaternion(Vec3(ext_neg[0], ext_neg[1], obb.extents.z), obb.orientation)
  delta1 = rotate_by_quaternion(Vec3(obb.extents.x, ext_neg[1], obb.extents.z), obb.orientation)
  delta2 = rotate_by_quaternion(Vec3(obb.extents.x, obb.extents.y, obb.extents.z), obb.orientation)
  delta3 = rotate_by_quaternion(Vec3(ext_neg[0], obb.extents.y, obb.extents.z), obb.orientation)

  corners = []
  corners.append(obb.center + delta0)
  corners.append(obb.center + delta1)
  corners.append(obb.center + delta2)
  corners.append(obb.center + delta3)
  corners.append(obb.center - delta2)
  corners.append(obb.center - delta3)
  corners.append(obb.center - delta0)
  corners.append(obb.center - delta1)
  return corners

def swap(a, b):
  temp = a
  a = b
  b = temp
 
def swap(a, b):
  for i in range(0, 3):
    swap(a[i], b[i])

def is_equal(a:Vec3, b:Vec3):
  c_epsi = 1e-6
  return abs(a.x - b.x) < c_epsi \
    and abs(a.y - b.y) < c_epsi \
    and abs(a.z - b.z) < c_epsi

def check_and_swap(extents:Vec3, obb_axis:[Vec3], k):
  v = [Vec3()] * 2
  v[0][k] = 1.0
  v[1][k] = -1.0

  for i in range(0, 3):
    if (i == k):
      continue
    for sign in range(0, 2):
      if is_equal(obb_axis[i], v[sign]):
        obb_axis[i] = v[0]
        swap(obb_axis[i], obb_axis[k])
        swap(extents[i], extents[k])
        return

def geodetic2ECEF(llz:Vec3):
  xyz = Vec3()
  lon_rad = math.radians(llz.x)
  lat_rad = math.radians(llz.y)
  cos_lon = math.cos(lon_rad)
  sin_lon = math.sin(lon_rad)
  cos_lat = math.cos(lat_rad)
  sin_lat = math.sin(lat_rad)

  # WGS_84 constant
  c_wgs84_equatorial_radius = 6378137.0      # semi-major
  c_wgs84_eccentricity      = 0.08181919092890624

  e2 = c_wgs84_eccentricity * c_wgs84_eccentricity
  norm = c_wgs84_equatorial_radius / math.sqrt(1.0 - e2 * sin_lat * sin_lat)

  xyz.x = (norm + llz.z) * cos_lat * cos_lon
  xyz.y = (norm + llz.z) * cos_lat * sin_lon
  xyz.z = (norm *(1.0 - e2) + llz.z) * sin_lat
  return xyz

def ECEF2geodetic( xyz:Vec3 ):
  #constants
  c_wgs84_equatorial_radius = 6378137.0; # semi-major
  c_wgs84_polar_radius      = 6356752.314245; # semi-minor
  c_wgs84_eccentricity      = 0.08181919092890624;
  
  llz = Vec3()
  a    = c_wgs84_equatorial_radius # spheroid.semi_major_axis
  b    = c_wgs84_polar_radius #  spheroid.semi_minor_axis
  e2   = c_wgs84_eccentricity * c_wgs84_eccentricity # spheroid.eccentricity_sqrd
  ep2  = (a*a- b*b) / (b*b) # spheroid.eccentricity_prime_sqrd

  in_x = xyz.y
  in_y = xyz.z
  in_z = xyz.x

  p = math.sqrt(in_z * in_z + in_x * in_x)
  theta = math.atan(in_y * a / (p * b))
  sin_theta3 = math.sin(theta)
  sin_theta3 = sin_theta3 * sin_theta3 * sin_theta3
  cos_theta3 = math.cos(theta)
  cos_theta3 = cos_theta3 * cos_theta3 * cos_theta3
  lon = math.atan2(in_x, in_z)
  lat = math.atan((in_y + ep2 * b * sin_theta3) / (p - e2 * a * cos_theta3))
  sinLat = math.sin(lat)
  n = a / math.sqrt(1.0 - (e2 * sinLat * sinLat))

  llz.z = (p / math.cos(lat)) - n
  c_180_div_pi = 180.0 / math.pi;
  llz.y = math.degrees(lat)
  llz.x = math.degrees(lon)
  return llz;

def rotation_matrix_to_quaternion(rotation_matrix:Mat4d):
  m = rotation_matrix
  if m[2][2] >= 0.0:
    s = m[1][1] + m[0][0]
    if s >= 0.0:
      w_sqr_4 = 1.0 + m[2][2] + s
      w_2 = math.sqrt(w_sqr_4)
      inv = 0.5 / w_2
      return Quaternion(
        (m[1][2] - m[2][1]) * inv,
        (m[2][0] - m[0][2]) * inv,
        (m[0][1] - m[1][0]) * inv,
         0.5 * w_2
      )
    else:
      z_sqr_4 = 1.0 + m[2][2] - s
      z_2 = math.sqrt(z_sqr_4)
      inv = 0.5 / z_2
      return Quaternion(
        (m[0][2] + m[2][0]) * inv,
        (m[1][2] + m[2][1]) * inv,
        0.5 * z_2,
        (m[0][1] - m[1][0]) * inv
      )
  else:
    d = m[1][1] - m[0][0]
    if d >= 0.0:
      y_sqr_4 = 1.0 - m[2][2] + d
      y_2 = math.sqrt(y_sqr_4)
      inv = 0.5 / y_2
      return Quaternion(
        (m[0][1] + m[1][0]) * inv,
        0.5 * y_2,
        (m[1][2] + m[2][1]) * inv,
        (m[2][0] - m[0][2]) * inv
      )
    else:
      x_sqr_4 = 1.0 - m[2][2] - d
      x_2 = math.sqrt(x_sqr_4)
      inv = 0.5 / x_2
      return Quaternion(
        0.5 * x_2,
        (m[0][1] + m[1][0]) * inv,
        (m[0][2] + m[2][0]) * inv,
        (m[1][2] - m[2][1]) * inv
      )

def snap_to_aabb(obb:Obb, obb_axis:[Vec3]):
  for i in range(3):
    check_and_swap(obb.extents, obb_axis, i)

def compute_obb_from_points(points):
  obb = Obb()
  if len(points) == 0:
    obb.center = Vec3()
    obb.orientation = Quaternion(0.0, 0.0, 0.0, 1) # identity quaternion
    obb.extents = Vec3(math.inf, math.inf, math.inf)
    return
  
  origin = sum(points, Vec3()) * (1.0 / len(points))

  obb_axis = [Vec3()] * 3
  # init as AABB..  it will be used if convexoid degraded into a point
  obb_axis[0] = Vec3(1., 0., 0.)
  obb_axis[1] = Vec3(0., 1., 0.)
  obb_axis[2] = Vec3(0., 0., 1.)

  #now OBB axes are determined, calculate OBB with these axes for the whole point set
  extend_obb(origin, points, obb, obb_axis)
  
  # snap to AABB
  snap_to_aabb(obb, obb_axis)
  
  R = Mat4d()
  R._11, R._12, R._13, R._14 = obb_axis[0].x, obb_axis[0].y, obb_axis[0].z, 0.0
  R._21, R._22, R._23, R._24 = obb_axis[1].x, obb_axis[1].y, obb_axis[1].z, 0.0

  sign = dot(cross(obb_axis[0], obb_axis[1]), obb_axis[2])

  R._31 = (-obb_axis[2].x, obb_axis[2].x) [sign > 0.0]
  R._32 = (-obb_axis[2].y, obb_axis[2].y) [sign > 0.0]
  R._33 = (-obb_axis[2].z, obb_axis[2].z) [sign > 0.0]
  R._34 = 0.0

  R._41 = 0.0
  R._42 = 0.0
  R._43 = 0.0
  R._44 = 1.0

  obb.orientation = rotation_matrix_to_quaternion(R)
  return obb

class Simple_obb_merger:
  m_obbs = []
  m_is_gcs = False
  def __init__(self):
    self.m_is_gcs = False
    self.m_obbs = []  # json dict
  def add_obb(self, obb:Obb):
    self.m_obbs.append(obb)
    
  def merge_obb(self):
    extent = []
    extent.append(Vec3(math.inf, math.inf, math.inf))
    extent.append(Vec3(-math.inf, -math.inf, -math.inf))
    points = [Vec3()] * (len(self.m_obbs) * 8)
    next_point_idx= 0
    for obb in self.m_obbs:
      if (self.m_is_gcs):
        obb.center = geodetic2ECEF(obb.center)
      
      corners = get_corners(obb)
      #update extent
      for corner in corners:
        #update points
        points[next_point_idx] = corner
        next_point_idx += 1
        #update extent
        extent[0] = min_vec3(extent[0], corner)
        extent[1] = max_vec3(extent[1], corner)
        
    obb = compute_obb_from_points(points)
    
    if self.m_is_gcs:
      obb.center = ECEF2geodetic(obb.center)
      extent[0] = ECEF2geodetic(extent[0])
      extent[1] = ECEF2geodetic(extent[1])
    
    return obb, extent

def read_file(file_path:str, uncompress_gzip=True):
  try:
    data:str
    is_gzip = file_path.endswith(".gz")
    if (not is_gzip or not uncompress_gzip):
      with open(file_path, 'rb') as file:
        return file.read().decode('utf-8')
    else:
      with gzip.open(file_path, 'rb') as file:
         return file.read().decode('utf-8')
  except IOError as err:
    print(err)

def write_file(file_path:str, data:str, compress_gzip=False):
  try:
    is_gzip = file_path.endswith(".gz")
    data_bytes = data.encode('utf-8')
    if (not is_gzip or not compress_gzip):
      with open(file_path, 'wb') as file:
        file.write(data_bytes)
        return True
    else:
      with gzip.open(file_path, 'wb') as file:
        file.write(data_bytes)
        return True
  except IOError as err:
    print(err)
    return False

def load_json(file_path:str):
  data = read_file(file_path, True)
  return json.loads(data)

def save_json(file_path:str, jo:json, compress_gzip=True):
  data = json.dumps(jo)
  return write_file(file_path, data, compress_gzip)
    
def get_path_in_dir(abs_path:str, root_dir:str):
  return abs_path[len(root_dir)+1:]

def get_new_node_path(node_path:str, offset:int):
  split_path = node_path.split(os.sep)
  count = len(split_path)
  current_id =  int(split_path[count-1])
  split_path[count-1] = str(current_id + offset)
  return os.path.join(*split_path)

def try_copy_recursive(src:str, dst:str):
  try:
    os.symlink(src, dst)
    return True
  except OSError as exc:
    try:
      if exc.errno in (errno.ENOTDIR, errno.EINVAL):
        shutil.copy(src, dst)
        return True
    except OSError as exc2:
      print(exc2)
      return False

def create_output_dir(output_dir:str, exists_ok=True):
  dirPath = Path(output_dir)
  try:
    if dirPath.exists():
      if exists_ok:
        return True # nothing to do
      if len(os.listdir(output_dir)):
        print(f"Directory {output_dir} must be empty")
        return False
      return True # nothing left to do
    dirPath.mkdir(parents=True,)
    return True
  except IOError as err:
    print(err)
    return False

def is_well_known_gcs(layer:dict):
  well_known_ids =[ 4326, 4979, 4490 ]
  
  sr = layer["spatialReference"]
  latest_wkid = sr["latestWkid"]
  if latest_wkid in well_known_ids:
    return True

  wkid = sr["wkid"]
  if wkid in well_known_ids:
    return True
  return False

def check_layer_desc(layer:dict):
  nodepages = layer["nodePages"]
  if not nodepages:
    return False
  # expect rootIndex at index=0
  rootIndex = nodepages.get("rootIndex")
  if rootIndex and rootIndex != 0:
      return False

  nodesPerPage = nodepages["nodesPerPage"]
  if not nodesPerPage:
    return False
  return nodesPerPage
  
class Eslpk_merger:
  m_layer_json = {}      # copy first 3dSceneLayer found. update it's extent (and full extent) before saving
  m_root_node_children:list = []
  m_page_count = 1 # since we always add a new page 0
  m_part_count = 0 # only copying stats from first eslpk for now
  m_simple_merger = Simple_obb_merger()
  
  m_page_size = 0 # must be power of 2 less than 4096
  
  def __init__(self):
    pass
  
  def add_eslpk(self, eslpk_path:str, output_dir:str):
    # first get the layer defintion to determine the page size
    for entry in os.scandir(eslpk_path):
      if entry.name == "0.json.gz":
        layer = load_json(os.path.join(eslpk_path, "0.json.gz"))
        nodesPerPage = check_layer_desc(layer)
        if not nodesPerPage:
          return False
        
        # check page sizes are the same across all eslpk
        if not self.m_page_size:
          self.m_page_size = nodesPerPage
        else:
          if nodesPerPage != self.m_page_size:
            print(f"layer.nodesPerPage must match across all eslpk")
            return False
        
        self.m_simple_merger.m_is_gcs = is_well_known_gcs(layer)
        
        if not self.m_layer_json:
          self.m_layer_json = layer
    
    eslpk_offset = self.m_page_count * self.m_page_size
    is_ok = True # false if any update fails.

    for entry in os.scandir(eslpk_path):
      if not is_ok:
        return False
      if entry.is_dir():
        if (entry.name == '0'):
          for entry_0 in os.scandir(os.path.join(eslpk_path,entry.name)):
            if (entry_0.name == "nodepages"):				 
              self.__update_nodepages(entry_0.path, eslpk_offset, os.path.join(output_dir,'0', "nodepages"))
            elif (entry_0.name == "nodes"):
              self.__update_nodes(entry_0.path, os.path.join(output_dir,'0', "nodes"), eslpk_offset)
            elif (entry_0.name == "statistics"):
              self.__update_statistics(entry_0.path, os.path.join(output_dir,'0', "statistics"))
      elif (entry.is_file()):
        if entry.name == "0.json.gz":
          pass #already handled this case, above
      else:
        print(f"\tDropping {entry.name}")
      
    self.m_part_count += 1
    self.m_root_node_children.append(eslpk_offset)
    return True

  def finalize(self, root_folder:str, output_dir:str):  
    # merge obbs and get new extent
    obb, extent = self.m_simple_merger.merge_obb()

    # update layer extent with result
    store_extent_jo = self.m_layer_json.get("store").get("extent")
    if store_extent_jo:
      self.m_layer_json["store"]["extent"] = [extent[0].x, extent[0].y, extent[1].x, extent[1].y]
  
    full_extent_jo = self.m_layer_json.get("fullExtent")
    if full_extent_jo:
      self.m_layer_json["fullExtent"]["xmin"] = extent[0].x
      self.m_layer_json["fullExtent"]["ymin"] = extent[0].y
      self.m_layer_json["fullExtent"]["zmin"] = extent[0].z
      self.m_layer_json["fullExtent"]["xmax"] = extent[1].x
      self.m_layer_json["fullExtent"]["ymax"] = extent[1].y
      self.m_layer_json["fullExtent"]["zmax"] = extent[1].z
    if os.path.exists(os.path.normpath(root_folder)+'_description.json'):
        description=load_json(os.path.normpath(root_folder)+'_description.json')
        self.m_layer_json.update(description)
    save_json(os.path.join(output_dir, "0.json.gz"), self.m_layer_json, True)
    sc_json={'serviceName':'merge','serviceVersion': "1.7",'layers':[self.m_layer_json],'supportedBindings':['REST']}
	
    save_json(os.path.join(output_dir,'..','..', "SceneServer.json.gz"), sc_json, True)																				   

    # update nodepage/0 obb with result
    node_jo = {}
    node_jo["index"] = 0
  
    obb_jo = {}
    obb_jo["center"] = [obb.center.x, obb.center.y, obb.center.z]
    obb_jo["halfSize"] = [obb.extents.x, obb.extents.y, obb.extents.z]
    obb_jo["quaternion"] = [obb.orientation.x, obb.orientation.y, obb.orientation.z, obb.orientation.w]
    node_jo["obb"] = obb_jo
  
    node_jo["children"] = self.m_root_node_children
    nodes_ja = []
    nodes_ja.append(node_jo)
    nodepage_jo = {}
    nodepage_jo["nodes"] = nodes_ja
  
    return save_json(os.path.join(output_dir,'0', "nodepages", "0.json.gz"), nodepage_jo, True)

  def __update_mesh_resource(self, obj:dict, key:str, slpk_offset:int):
    temp = obj.get(key)
    if not temp:
      return
    if key=="material" and   "resource" not in temp: #temp["resource"] is None:
      res_id:int= obj.get("geometry").get("resource")
    else:
      res_id:int = temp.get("resource")
    if res_id is None:
      print(str(temp)+' '+key)
    temp["resource"] = res_id + slpk_offset

  def __update_node_mesh(self, node:json, slpk_offset:int):
    mesh = node.get("mesh")
    if (not mesh):
      return
    self.__update_mesh_resource(mesh, "geometry", slpk_offset)
    self.__update_mesh_resource(mesh, "material", slpk_offset)
    self.__update_mesh_resource(mesh, "attribute", slpk_offset)

  def __update_nodepage(self, nodepage:dict, slpk_offset:int):
    nodes = nodepage["nodes"]
    root_box = Obb()
    for node in nodes:
      node_idx:int = node.get("index")
      node["index"] = node_idx + slpk_offset
      self.__update_node_mesh(node, slpk_offset)
      if (node_idx == 0 and root_box):
        root_box = to_obb(node.get("obb"))
      if node.get("children"):
        for i in range(len(node["children"])):
          node["children"][i] += slpk_offset
      
    return root_box

  def __update_nodepages(self, nodesPages_dir:str, eslpk_offset:int, output_dir:str):
    if not create_output_dir(output_dir, True):
      return False
    ext = ".json.gz"
    for nodepage in os.scandir(nodesPages_dir):
      nodepage_path_no_ext = nodepage.path[:-len(ext)]
      curr_page_id = int(get_path_in_dir(nodepage_path_no_ext, nodesPages_dir))
      new_page_id = curr_page_id + int(eslpk_offset / self.m_page_size)
    
      nodepage_jo = load_json(nodepage.path)
      root_box = self.__update_nodepage(nodepage_jo, eslpk_offset)
      if (curr_page_id == 0):
        self.m_simple_merger.add_obb(root_box)
      path_out = os.path.join(output_dir, str(new_page_id))
      path_out += ext
      save_json(path_out, nodepage_jo, True)

      self.m_page_count += 1
  
    return True

  #e.g., nodes_dir = <eslpk_path>/nodes
  def __update_nodes(self, nodes_dir:str, output_dir:str, offset:int):
    for node in os.scandir(nodes_dir):
      curr_node_id = get_path_in_dir(node.path, nodes_dir)
      if curr_node_id.isnumeric():
        new_node_id = str(int(curr_node_id) + offset)
        output_path = os.path.join(output_dir, new_node_id)
        if not os.path.exists(output_dir):
          os.makedirs(output_dir)
        if not try_copy_recursive(node.path, output_path):
          return False
      else:
        print (f"\tDropping: {node.path}")

  # not merging statistics. copy stats from first eslpk
  # TODO: merge statistics
  def __update_statistics(self, statistics_dir:str, output_dir:str):
    if self.m_part_count == 0:
      for stats_folder in os.scandir(statistics_dir):
        curr_path = get_path_in_dir(stats_folder.path, statistics_dir)
        #copy the entire folder
        if stats_folder.is_dir():
          try_copy_recursive(stats_folder.path, os.path.join(output_dir, curr_path))
    return True

def merge_eslpk(root_folder:str, output_dir:str, folder_list:str):
  eslpk_merger = Eslpk_merger()
  found = 0
  dir_list= os.listdir(root_folder)
  #csv File with slpk names
  entries=[]
  if folder_list == 'a':
    entries= [root_folder+ s for s in dir_list]
  else:
    with open(folder_list,'r') as csv_file:
      for line in csv_file:
        slpk = line.split(',')[6][:-1]
        entries.append(os.path.join(root_folder,slpk))
      
  for entry in entries:
  #for entry in sorted(os.scandir(root_folder), key=lambda e: e.name):
    if (os.path.isdir(entry)):
      dir_list.remove(os.path.basename(entry))
      #  path = os.path.normpath(entry.path)
      path = os.path.normpath(os.path.join(entry,'SceneServer/layers'))
      #if entry.name.endswith(".eslpk"):
      found += 1
      print(f"Merging: {path}")
      if not eslpk_merger.add_eslpk(path, os.path.normpath(output_dir)):
          return False

  print() # blank line
  if found > 0:
    if not eslpk_merger.finalize(root_folder, output_dir):
      return False
    print(f"Merged {found} eslpks into {output_dir}")
  else:
    print(f"No eslpk found in {root_folder}")
  if dir_list:
    with open(os.path.join(root_folder,'slpk.delete'), 'w') as fp:
      for item in dir_list:
        # write each item on a new line
        fp.write("%s\n" % item)
  return True

def extract_slpks(source_folder, eslpk_folder):
    
    for slpk_path in glob.glob(os.path.join(source_folder,'*.slpk')):
      slpk_name=os.path.splitext(os.path.basename(slpk_path))[0]
      eslpk_path = os.path.join(eslpk_folder,slpk_name,'SceneServer','layers','0')
      create_output_dir(eslpk_path,False)
      with zipfile.ZipFile(slpk_path,'r') as zip_file:
        zip_file.extractall(eslpk_path)
      shutil.move(os.path.join(eslpk_path,'3dSceneLayer.json.gz'),os.path.join(eslpk_path,'..','0.json.gz'))
      layer= load_json(os.path.join(eslpk_path,'..','0.json.gz'))
      sceneserver_json={"serviceName":slpk_name,"serviceVersion": "1.7","layers":[layer],"supportedBindings": ["REST"]}
      save_json(os.path.join(eslpk_folder,slpk_name,'SceneServer.json.gz'),sceneserver_json,True)
      print(os.path.join(eslpk_folder,slpk_name))
      
    
def print_disclaimer():
    print("********************** DISCLAIMER **********************************\n"
               "* This software tool is provided on an \"AS IS\" BASIS, WITHOUT      *\n"
               "* WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied. *\n"
               "********************************************************************\n"
               "\nIMPORTANT: \nProvided ESLPKs must be parts of the SAME input dataset that has been partitionned in advance\n")

def parse_command():
    ## argument parsing: 
  parser = argparse.ArgumentParser(description='This program merges eslpks found in source directory.',
                                  epilog='',
                                  add_help=True,
                                  argument_default=None, # Global argument default
                                  usage=__doc__)
    
  parser.add_argument('-s', '--source', action='store', dest='source_folder', required=True, nargs=1, help='path/to/folder/containing/eslpks')
  parser.add_argument('-e', '--eslpk', action='store', dest='eslpk_folder', required=True, nargs=1, help='path/to/folder/containing/eslpks')
  parser.add_argument('-t', '--target', action='store', dest='target_folder', required=True, nargs=1, help='output/eslpk/path/merged.eslpk')
  parser.add_argument('-l', '--list', action='store', dest='folder_list', required=False, default='all', nargs=1, help='output/eslpk/path/merged.csv')

  args = parser.parse_args();

  return args.source_folder[0], args.eslpk_folder[0], args.target_folder[0],args.folder_list[0]

def validate_input(source_folder,eslpk_folder, target_folder,folder_list):    
  if (not os.path.exists(source_folder)):
    print(f"Source: {source_folder} does not exist or inaccessible")
    return False
  if (not os.path.exists(eslpk_folder)):
    print(f"ESLPK Folder: {eslpk_folder} does not exist or inaccessible")
    return False
  
  extract_slpks(source_folder, eslpk_folder)
  # for output output/eslpk/path/merged.eslpk
  # merged.eslpk folder may not exist, but parent dir must exist
  if not os.path.exists(target_folder):
      parent_path = Path(target_folder).parent.absolute()  
      if not os.path.exists(parent_path):
        print(f"Target: {parent_path} does not exist or inaccessible")
        target_exists_ok=False
        if not create_output_dir(target_folder, target_exists_ok):
          print(f"Failed to create output directory or location was inaccessible: {target_folder}")
          print("[FAILURE]")
          return False
  return True

def main():
  start=time.time()
  print_disclaimer()

  source_folder, eslpk_folder, target_folder, folder_list = parse_command()
  
  
  
  if not validate_input(source_folder,eslpk_folder, target_folder, folder_list):
    print("input validation failed.")
    print("[FAILURE]")
    #return False



  if not merge_eslpk(eslpk_folder, target_folder, folder_list):
    print("[FAILURE]")
  else:
    print("[SUCCESS]")
  ende=time.time()
  print('%s Minuten' %((ende-start)/60))
  
if __name__=="__main__":
  main()

'''

