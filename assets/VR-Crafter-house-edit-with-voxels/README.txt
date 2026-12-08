VR-Crafter 3D Edit Before/After Mesh Cases (GLB, Y-up, normalized unit cube)

1) 01_local_edit_house_roof/  (VoxHammer Image-Conditioned Local Edit)
   - house_before_rev0.glb                    : Original generated Japanese house (before edit)
   - house_after_double_tier_roof_seed777.glb : After edit (Style A: raised double-tier pagoda roof, lower walls preserved)
   - house_after_temple_roof_seed123.glb      : After edit (Style B: curved upturned temple roof, lower walls preserved)
   - preview_seed777.png / preview_seed123.png: Multi-view comparison previews

   The voxels/ folder has three files for each house GLB, using the same base name:
   - *_voxels.glb: Light-gray cubic surface voxels with flat normals and exposed
     faces only. Import alongside the textured GLB to compare them in Blender
     or Unity. Both GLBs use the same Y-up coordinate frame and unit scale.
   - *_centers.ply: One point per occupied voxel at its center, in GLB Y-up
     world coordinates.
   - *_coords.json: grid_size (64), count, y_up_coords, and trellis_z_up_coords.
     The two coordinate lists use the same point order. Indices range from 0
     to 63. A Y-up index (x, y, z) maps to TRELLIS Z-up as (x, 63 - z, y),
     using the inverse of TRELLIS's glTF export rotation.

   The fixed grid has pitch 1/64 and spans [-0.5, 0.5] on each axis. Voxelization
   follows the textured triangle surfaces. The before and after meshes share the
   same grid origin and pitch.

   Surface voxel counts are 15,855 (rev0), 17,776 (seed777), and 15,541 (seed123).
   Below Y index 36, seed777 retains 99.54% of the original occupied cells
   and seed123 retains 98.97%. Intersection-over-union in the same region is
   83.03% for seed777 and 97.00% for seed123. Seed777 adds 2,275 cells there.
   The house ZIP includes these voxel files, the textured house GLBs, both house
   previews, and this README.

2) 02_amodal3r_occlusion_completion/  (Amodal3R Occlusion Completion)
   - bottle_ref.glb -> bottle_amodal_completed.glb
   - backpack_ref.glb -> backpack_amodal_completed.glb
   - house_before_rev0.glb -> house_amodal_completed.glb
   - preview_amodal3r.png: Multi-view comparison preview
