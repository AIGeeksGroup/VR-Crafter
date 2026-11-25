#if UNITY_EDITOR
using System;
using System.Collections.Generic;
using Unity.Collections;
using UnityEditor;
using UnityEngine;

/// <summary>Top triangle surface at 9 x 9 fixed positions in one horizontal voxel cell.</summary>
internal static class RoofSurfaceHeight
{
    private const int Samples = 9;

    internal static float[] Measure(ModelGenerationServerTest_Voxel generator, Vector2Int cell, int direction = 2)
    {
        var highest = new float[Samples*Samples];
        Array.Fill(highest, float.NegativeInfinity);
        int axis=Mathf.Abs(direction)-1, u=axis==0 ? 2 : 0, v=axis==1 ? 2 : 1;
        Vector3Int gridCenter=default;
        gridCenter[u]=cell.x;
        gridCenter[v]=cell.y;
        Vector3 center = GeneratedVoxel.GridToLocal(gridCenter, generator.GridSize, generator.VoxelSize);
        var worldToCell = Matrix4x4.Scale(Vector3.one / generator.VoxelSize) *
                          Matrix4x4.Translate(-center) * generator.VoxelRoot.worldToLocalMatrix;
        foreach (var filter in generator.LoadedModel.GetComponentsInChildren<MeshFilter>())
        {
            var mesh = filter.sharedMesh;
            if (mesh == null) continue;
            using var data = MeshUtility.AcquireReadOnlyMeshData(mesh);
            var source = data[0];
            using var vertices = new NativeArray<Vector3>(source.vertexCount, Allocator.TempJob);
            source.GetVertices(vertices);
            var transform = worldToCell * filter.transform.localToWorldMatrix;
            var positions = new Vector3[vertices.Length];
            for (int i=0; i<positions.Length; i++)
            {
                var p=transform.MultiplyPoint3x4(vertices[i]);
                positions[i]=new Vector3(p[u],System.Math.Sign(direction)*p[axis],p[v]);
            }
            for (int sub=0; sub<source.subMeshCount; sub++)
            {
                var part = source.GetSubMesh(sub);
                if (part.topology != MeshTopology.Triangles) continue;
                using var indices = new NativeArray<int>(part.indexCount, Allocator.TempJob);
                source.GetIndices(indices,sub);
                for (int i=0; i+2<indices.Length; i+=3)
                    SampleTriangle(positions[indices[i]],positions[indices[i+1]],positions[indices[i+2]],highest);
            }
        }
        return highest;
    }

    private static void SampleTriangle(Vector3 a,Vector3 b,Vector3 c,float[] highest)
    {
        if ((a.x < -.5f && b.x < -.5f && c.x < -.5f) || (a.x > .5f && b.x > .5f && c.x > .5f) ||
            (a.z < -.5f && b.z < -.5f && c.z < -.5f) || (a.z > .5f && b.z > .5f && c.z > .5f)) return;
        var ab = b-a;
        var ac = c-a;
        float area = ab.x*ac.z - ab.z*ac.x;
        if (Mathf.Abs(area)<1e-10f) return;
        for (int z=0; z<Samples; z++)
        for (int x=0; x<Samples; x++)
        {
            float dx = (x+.5f)/Samples-.5f-a.x;
            float dz = (z+.5f)/Samples-.5f-a.z;
            float u = (dx*ac.z-dz*ac.x)/area;
            float v = (ab.x*dz-ab.z*dx)/area;
            if (u<0 || v<0 || u+v>1) continue;
            int i = z*Samples+x;
            highest[i] = Mathf.Max(highest[i],a.y+u*ab.y+v*ac.y);
        }
    }

    internal static string Compare(float[] before,float[] after,Vector2Int cell,string label="Roof")
    {
        var changes = new List<float>(before.Length);
        for (int i=0; i<before.Length; i++)
            if (!float.IsInfinity(before[i]) && !float.IsInfinity(after[i])) changes.Add(after[i]-before[i]);
        if (changes.Count==0) return $"{label} {cell}: no paired surface samples.";
        changes.Sort();
        float median = .5f*(changes[(changes.Count-1)/2]+changes[changes.Count/2]);
        return $"{label} {cell}: {median:+0.00;-0.00;0.00} cells (median, {changes.Count}/{before.Length} samples).";
    }
}
#endif
