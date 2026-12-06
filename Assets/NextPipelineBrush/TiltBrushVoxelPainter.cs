using System.Collections.Generic;
using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.InputSystem;
using UnityEngine.Rendering;

public enum BrushToolMode { Add, Erase }

[DefaultExecutionOrder(100)]
public sealed class TiltBrushVoxelPainter : MonoBehaviour
{
    public static readonly Color AddColor = new Color(0.10f, 0.92f, 1.0f, 0.95f);
    public static readonly Color EraseColor = new Color(1.0f, 0.22f, 0.48f, 0.95f);
    public const float MinRadius = 0.025f;
    public const float MaxRadius = 0.12f;
    private const int Resolution = 64;
    private const float CellSize = 1f / Resolution;
    private const float PointSpacing = 0.008f;

    [SerializeField] public Transform modelRoot;
    [SerializeField] public Transform vrBrushTip;
    [Range(MinRadius, MaxRadius)] public float brushRadius = 0.05f;
    public bool showDebugVoxels = false;
    public bool PaintingEnabled { get; set; } = true;

    public BrushToolMode ToolMode
    {
        get => toolMode;
        set
        {
            if (toolMode == value) return;
            EndStroke();
            toolMode = value;
            if (cursor) cursor.sharedMaterial = CursorMaterial(value);
        }
    }

    public int StrokeCount => strokes.Count;
    public int HiddenVoxelCount => occupied.Count;
    public int SelectionRevision { get; private set; }

    private sealed class Stroke
    {
        public BrushToolMode mode;
        public float radius;
        public GameObject visual;
        public LineRenderer halo, ribbon, core;
        public readonly List<Vector3> points = new List<Vector3>();
        public readonly HashSet<Vector3Int> cells = new HashSet<Vector3Int>();
    }

    private readonly List<Stroke> strokes = new List<Stroke>();
    private readonly HashSet<Vector3Int> occupied = new HashSet<Vector3Int>();
    private readonly RaycastHit[] hitBuffer = new RaycastHit[64];
    private readonly List<Matrix4x4[]> debugBatches = new List<Matrix4x4[]>();
    private BrushToolMode toolMode;
    private Stroke activeStroke;
    private bool usingVr, orbiting, cameraInitialized, strokesVisible = true;
    private int debugRevision = -1;
    private Matrix4x4 debugTransform;
    private Plane depthPlane;
    private Vector3 pointerPosition;
    private float yaw, pitch, distance, targetYaw, targetPitch, targetDistance;
    private Camera viewCamera;
    private Renderer cursor;
    private ParticleSystem sparks;
    private Mesh cube;
    private Material glow, addCursor, eraseCursor, debugMaterial;

    private void Awake()
    {
        glow = CreateGlowMaterial();
        addCursor = CreateTintedMaterial("Add Brush Cursor", WithAlpha(AddColor, 0.22f));
        eraseCursor = CreateTintedMaterial("Erase Brush Cursor", WithAlpha(EraseColor, 0.22f));

        var sphere = GameObject.CreatePrimitive(PrimitiveType.Sphere);
        sphere.name = "Brush Cursor";
        sphere.transform.SetParent(transform, false);
        var collider = sphere.GetComponent<Collider>();
        collider.enabled = false;
        Destroy(collider);
        cursor = sphere.GetComponent<Renderer>();
        cursor.sharedMaterial = CursorMaterial(toolMode);
        cursor.shadowCastingMode = ShadowCastingMode.Off;
        cursor.receiveShadows = false;
        sphere.SetActive(false);

        var sparkObject = new GameObject("Brush Sparks");
        sparkObject.transform.SetParent(transform, false);
        sparks = sparkObject.AddComponent<ParticleSystem>();
        var main = sparks.main;
        main.loop = true;
        main.simulationSpace = ParticleSystemSimulationSpace.World;
        main.startLifetime = new ParticleSystem.MinMaxCurve(0.18f, 0.42f);
        main.startSize = new ParticleSystem.MinMaxCurve(0.002f, 0.006f);
        main.startSpeed = new ParticleSystem.MinMaxCurve(0.025f, 0.13f);
        main.gravityModifier = -0.06f;
        main.maxParticles = 128;
        var shape = sparks.shape;
        shape.shapeType = ParticleSystemShapeType.Sphere;
        shape.radius = 0.018f;
        var emission = sparks.emission;
        emission.rateOverTime = 56f;
        emission.enabled = false;
        var fade = sparks.colorOverLifetime;
        fade.enabled = true;
        fade.color = new ParticleSystem.MinMaxGradient(new Gradient
        {
            colorKeys = new[] { new GradientColorKey(Color.white, 0f), new GradientColorKey(Color.white, 1f) },
            alphaKeys = new[] { new GradientAlphaKey(0.8f, 0f), new GradientAlphaKey(0f, 1f) }
        });
        var sparkRenderer = sparkObject.GetComponent<ParticleSystemRenderer>();
        sparkRenderer.sharedMaterial = glow;
        sparkRenderer.shadowCastingMode = ShadowCastingMode.Off;
        sparkRenderer.receiveShadows = false;
        sparks.Stop(true, ParticleSystemStopBehavior.StopEmittingAndClear);
    }

    private void Update()
    {
        if (!modelRoot) return;
        if (!PaintingEnabled && (activeStroke != null || usingVr)) EndStroke();
        if (usingVr)
        {
            if (vrBrushTip) UpdateVrStroke(vrBrushTip.position);
            return;
        }

        if (!viewCamera)
        {
            viewCamera = Camera.main;
            cameraInitialized = false;
        }
        if (!viewCamera) return;
        if (!cameraInitialized) InitializeCamera();
        Mouse mouse = Mouse.current;
        Keyboard keyboard = Keyboard.current;
        bool overUI = EventSystem.current != null && EventSystem.current.IsPointerOverGameObject();
        bool typing = EventSystem.current != null && EventSystem.current.currentSelectedGameObject &&
            EventSystem.current.currentSelectedGameObject.TryGetComponent(out UnityEngine.UI.InputField field) && field.isFocused;

        if (PaintingEnabled && !typing && keyboard != null && keyboard.ctrlKey.isPressed && keyboard.zKey.wasPressedThisFrame)
            UndoStroke();

        if (mouse == null || overUI)
        {
            EndStroke();
            orbiting = false;
            cursor.gameObject.SetActive(false);
            UpdateCamera();
            return;
        }

        float scroll = mouse.scroll.ReadValue().y;
        if (scroll != 0f)
        {
            if (keyboard != null && keyboard.shiftKey.isPressed)
                brushRadius = Mathf.Clamp(brushRadius + Mathf.Clamp(scroll / 120f, -3f, 3f) * 0.008f, MinRadius, MaxRadius);
            else
                targetDistance = Mathf.Clamp(targetDistance * Mathf.Exp(-Mathf.Clamp(scroll / 120f, -3f, 3f) * 0.12f), 0.9f, 3.6f);
        }

        if (mouse.rightButton.wasPressedThisFrame)
        {
            EndStroke();
            orbiting = true;
        }
        if (!mouse.rightButton.isPressed) orbiting = false;
        if (orbiting)
        {
            Vector2 delta = mouse.delta.ReadValue();
            targetYaw += delta.x * 0.25f;
            targetPitch = Mathf.Clamp(targetPitch - delta.y * 0.25f, -75f, 80f);
        }
        UpdateCamera();

        if (!PaintingEnabled || orbiting)
        {
            cursor.gameObject.SetActive(false);
            return;
        }

        Ray ray = viewCamera.ScreenPointToRay(mouse.position.ReadValue());
        if (activeStroke != null && !mouse.leftButton.isPressed) EndStroke();
        bool continuing = activeStroke != null;
        if (!TryPointer(ray, continuing, out Vector3 target))
        {
            cursor.gameObject.SetActive(false);
            return;
        }

        pointerPosition = continuing ? Vector3.Lerp(pointerPosition, target, 1f - Mathf.Exp(-26f * Time.unscaledDeltaTime)) : target;
        if (mouse.leftButton.wasPressedThisFrame) StartStroke(pointerPosition, false);
        else if (continuing) AppendPoint(pointerPosition);
        ShowCursor(pointerPosition);
    }

    private void InitializeCamera()
    {
        Vector3 offset = viewCamera.transform.position - modelRoot.position;
        float length = Mathf.Max(offset.magnitude, 0.001f);
        distance = targetDistance = Mathf.Clamp(length, 0.9f, 3.6f);
        yaw = targetYaw = Mathf.Atan2(offset.x, offset.z) * Mathf.Rad2Deg;
        pitch = targetPitch = Mathf.Clamp(Mathf.Asin(offset.y / length) * Mathf.Rad2Deg, -75f, 80f);
        cameraInitialized = true;
    }

    private void UpdateCamera()
    {
        float t = 1f - Mathf.Exp(-16f * Time.unscaledDeltaTime);
        yaw = Mathf.Lerp(yaw, targetYaw, t);
        pitch = Mathf.Lerp(pitch, targetPitch, t);
        distance = Mathf.Lerp(distance, targetDistance, t);
        Vector3 offset = Quaternion.Euler(-pitch, yaw, 0f) * Vector3.forward * distance;
        viewCamera.transform.SetPositionAndRotation(modelRoot.position + offset, Quaternion.LookRotation(-offset));
    }

    private bool TryPointer(Ray ray, bool continuing, out Vector3 position)
    {
        int count = Physics.RaycastNonAlloc(ray, hitBuffer, 30f, Physics.DefaultRaycastLayers, QueryTriggerInteraction.Ignore);
        RaycastHit[] hits = hitBuffer;
        if (count == hitBuffer.Length)
        {
            hits = Physics.RaycastAll(ray, 30f, Physics.DefaultRaycastLayers, QueryTriggerInteraction.Ignore);
            count = hits.Length;
        }

        RaycastHit nearest = default;
        float nearestDistance = float.PositiveInfinity;
        for (int i = 0; i < count; i++)
        {
            RaycastHit hit = hits[i];
            if (hit.distance >= nearestDistance || !(hit.collider is MeshCollider) ||
                !hit.transform.IsChildOf(modelRoot)) continue;
            nearest = hit;
            nearestDistance = hit.distance;
        }

        if (nearest.collider)
        {
            float radius = continuing ? activeStroke.radius : brushRadius;
            float offset = toolMode == BrushToolMode.Add ? 0.45f : -0.25f;
            position = nearest.point + nearest.normal * (radius * offset);
            depthPlane = new Plane(viewCamera.transform.forward, position);
            return true;
        }

        if (!continuing) depthPlane = new Plane(viewCamera.transform.forward, modelRoot.position);
        bool found = depthPlane.Raycast(ray, out float enter);
        position = ray.GetPoint(enter);
        return found;
    }

    public void BeginVrStroke()
    {
        if (!PaintingEnabled || !modelRoot) return;
        EndStroke();
        usingVr = true;
        if (vrBrushTip) UpdateVrStroke(vrBrushTip.position);
    }

    public void UpdateVrStroke(Vector3 worldPos)
    {
        if (!usingVr || !PaintingEnabled) return;
        if (activeStroke == null) StartStroke(worldPos, true);
        else AppendPoint(worldPos);
        ShowCursor(worldPos);
    }

    public void EndVrStroke()
    {
        if (!usingVr) return;
        EndStroke();
        cursor.gameObject.SetActive(false);
    }

    private void StartStroke(Vector3 worldPos, bool vr)
    {
        EndStroke();
        usingVr = vr;
        var stroke = new Stroke { mode = toolMode, radius = brushRadius, visual = new GameObject(toolMode + " Stroke") };
        stroke.visual.transform.SetParent(modelRoot, false);
        stroke.visual.SetActive(strokesVisible);
        Color color = toolMode == BrushToolMode.Add ? AddColor : EraseColor;
        stroke.halo = MakeRibbon(stroke.visual.transform, "Glow", stroke.radius * 1.25f, WithAlpha(color, 0.15f), 1);
        stroke.ribbon = MakeRibbon(stroke.visual.transform, "Ribbon", stroke.radius * 0.58f, WithAlpha(color, 0.65f), 2);
        stroke.core = MakeRibbon(stroke.visual.transform, "Core", stroke.radius * 0.19f, Color.Lerp(color, Color.white, 0.72f), 3);
        strokes.Add(stroke);
        activeStroke = stroke;
        var main = sparks.main;
        main.startColor = Color.Lerp(color, Color.white, 0.40f);
        sparks.transform.position = worldPos;
        var emission = sparks.emission;
        emission.enabled = true;
        sparks.Play();
        AppendPoint(worldPos);
    }

    private LineRenderer MakeRibbon(Transform parent, string label, float width, Color color, int order)
    {
        var obj = new GameObject(label);
        obj.transform.SetParent(parent, false);
        var line = obj.AddComponent<LineRenderer>();
        line.sharedMaterial = glow;
        line.useWorldSpace = false;
        line.alignment = LineAlignment.View;
        line.widthMultiplier = width;
        line.widthCurve = AnimationCurve.Linear(0f, 1f, 1f, 1f);
        line.colorGradient = new Gradient
        {
            colorKeys = new[] { new GradientColorKey(color, 0f), new GradientColorKey(Color.Lerp(color, Color.white, 0.24f), 0.55f), new GradientColorKey(color, 1f) },
            alphaKeys = new[] { new GradientAlphaKey(color.a * 0.55f, 0f), new GradientAlphaKey(color.a, 0.12f),
                new GradientAlphaKey(color.a, 0.88f), new GradientAlphaKey(color.a * 0.55f, 1f) }
        };
        line.numCapVertices = 8;
        line.numCornerVertices = 6;
        line.shadowCastingMode = ShadowCastingMode.Off;
        line.receiveShadows = false;
        line.sortingOrder = order;
        return line;
    }

    private void AppendPoint(Vector3 worldPos)
    {
        Stroke stroke = activeStroke;
        int count = stroke.points.Count;
        Vector3 point = modelRoot.InverseTransformPoint(worldPos);
        Vector3 previous = count == 0 ? point : stroke.points[count - 1];
        if (count > 0 && (point - previous).sqrMagnitude < PointSpacing * PointSpacing) return;

        stroke.points.Add(point);
        Vector3 smoothed = count > 1 ? (stroke.points[count - 2] + 2f * previous + point) * 0.25f : previous;
        ExtendRibbon(stroke.halo, count, point, smoothed);
        ExtendRibbon(stroke.ribbon, count, point, smoothed);
        ExtendRibbon(stroke.core, count, point, smoothed);
        Rasterize(stroke, previous, point);
        SelectionRevision++;
    }

    private static void ExtendRibbon(LineRenderer line, int oldCount, Vector3 point, Vector3 smoothed)
    {
        line.positionCount = Mathf.Max(2, oldCount + 1);
        if (oldCount == 0)
        {
            line.SetPosition(0, point);
            line.SetPosition(1, point + Vector3.right * 0.0001f);
            return;
        }
        if (oldCount > 1) line.SetPosition(oldCount - 1, smoothed);
        line.SetPosition(oldCount, point);
    }

    private void ShowCursor(Vector3 position)
    {
        cursor.transform.position = position;
        float radius = activeStroke == null ? brushRadius : activeStroke.radius;
        cursor.transform.localScale = Vector3.one * (2f * radius);
        cursor.gameObject.SetActive(true);
        if (activeStroke != null) sparks.transform.position = position;
    }

    private void EndStroke()
    {
        usingVr = false;
        if (activeStroke == null) return;
        activeStroke = null;
        sparks.Stop(true, ParticleSystemStopBehavior.StopEmitting);
    }

    public void UndoStroke()
    {
        EndStroke();
        if (strokes.Count == 0) return;
        int last = strokes.Count - 1;
        Destroy(strokes[last].visual);
        strokes.RemoveAt(last);
        occupied.Clear();
        foreach (Stroke stroke in strokes) occupied.UnionWith(stroke.cells);
        SelectionRevision++;
    }

    public void ClearStrokes()
    {
        EndStroke();
        if (sparks) sparks.Clear();
        foreach (Stroke stroke in strokes) Destroy(stroke.visual);
        strokes.Clear();
        occupied.Clear();
        SelectionRevision++;
    }

    public void SetStrokeVisibility(bool visible)
    {
        strokesVisible = visible;
        foreach (Stroke stroke in strokes) stroke.visual.SetActive(visible);
        if (!visible && sparks) sparks.Clear();
    }

    // Unity XYZ cell indices are sent as-is; the server performs the TRELLIS axis conversion.
    public Vector3Int WorldToCell(Vector3 worldPos)
    {
        return LocalToCell(modelRoot.InverseTransformPoint(worldPos));
    }

    private static Vector3Int LocalToCell(Vector3 point)
    {
        return Vector3Int.FloorToInt((point + Vector3.one * 0.5f) * Resolution);
    }

    private static bool Inside(Vector3Int cell)
    {
        return (uint)cell.x < Resolution && (uint)cell.y < Resolution && (uint)cell.z < Resolution;
    }

    private static Vector3 CellCenter(Vector3Int cell)
    {
        return ((Vector3)cell + Vector3.one * 0.5f) * CellSize - Vector3.one * 0.5f;
    }

    private void Rasterize(Stroke stroke, Vector3 a, Vector3 b)
    {
        Vector3 extent = Vector3.one * stroke.radius;
        Vector3Int min = Vector3Int.Max(Vector3Int.zero, LocalToCell(Vector3.Min(a, b) - extent));
        Vector3Int max = Vector3Int.Min(Vector3Int.one * (Resolution - 1), LocalToCell(Vector3.Max(a, b) + extent));
        Vector3 delta = b - a;
        float lengthSquared = delta.sqrMagnitude;
        float inverseLengthSquared = lengthSquared > 0f ? 1f / lengthSquared : 0f;
        float radiusSquared = stroke.radius * stroke.radius;

        for (int z = min.z; z <= max.z; z++)
        for (int y = min.y; y <= max.y; y++)
        for (int x = min.x; x <= max.x; x++)
        {
            var cell = new Vector3Int(x, y, z);
            Vector3 offset = CellCenter(cell) - a;
            float t = Mathf.Clamp01(Vector3.Dot(offset, delta) * inverseLengthSquared);
            if ((offset - delta * t).sqrMagnitude > radiusSquared) continue;
            if (stroke.cells.Add(cell)) occupied.Add(cell);
        }
    }

    public void GetVoxelSelection(out List<Vector3Int> editVoxels, out List<Vector3Int> addVoxels)
    {
        bool add = toolMode == BrushToolMode.Add;
        var selected = new HashSet<Vector3Int>();
        foreach (Stroke stroke in strokes)
            if (stroke.mode == toolMode) selected.UnionWith(stroke.cells);

        var dilated = new HashSet<Vector3Int>();
        int radius = add ? 2 : 1;
        foreach (Vector3Int cell in selected)
        {
            for (int z = -radius; z <= radius; z++)
            for (int y = -radius; y <= radius; y++)
            for (int x = -radius; x <= radius; x++)
            {
                var neighbor = cell + new Vector3Int(x, y, z);
                if (Inside(neighbor)) dilated.Add(neighbor);
            }
        }
        editVoxels = SortedCells(dilated);
        addVoxels = add ? SortedCells(selected) : new List<Vector3Int>();
    }

    private static List<Vector3Int> SortedCells(HashSet<Vector3Int> cells)
    {
        var sorted = new List<Vector3Int>(cells);
        sorted.Sort((a, b) => (a.x + Resolution * (a.y + Resolution * a.z)).CompareTo(b.x + Resolution * (b.y + Resolution * b.z)));
        return sorted;
    }

    private void LateUpdate()
    {
        if (!showDebugVoxels || !strokesVisible || !modelRoot || occupied.Count == 0 || !SystemInfo.supportsInstancing) return;
        if (!debugMaterial) PrepareDebugOverlay();
        if (!debugMaterial || !cube) return;

        Matrix4x4 matrix = modelRoot.localToWorldMatrix;
        if (debugRevision != SelectionRevision || debugTransform != matrix)
        {
            debugRevision = SelectionRevision;
            debugTransform = matrix;
            int batchCount = (occupied.Count + 1022) / 1023;
            while (debugBatches.Count < batchCount) debugBatches.Add(new Matrix4x4[1023]);
            Vector3 scale = Vector3.one * (CellSize * 0.86f);
            int index = 0;
            foreach (Vector3Int cell in occupied)
            {
                debugBatches[index / 1023][index % 1023] = matrix * Matrix4x4.TRS(CellCenter(cell), Quaternion.identity, scale);
                index++;
            }
        }

        for (int offset = 0; offset < occupied.Count; offset += 1023)
        {
#pragma warning disable CS0618 // DrawMeshInstanced keeps the explicit 1023-cell batch contract.
            Graphics.DrawMeshInstanced(cube, 0, debugMaterial, debugBatches[offset / 1023],
                Mathf.Min(1023, occupied.Count - offset), null, ShadowCastingMode.Off, false);
#pragma warning restore CS0618
        }
    }

    private void PrepareDebugOverlay()
    {
        var primitive = GameObject.CreatePrimitive(PrimitiveType.Cube);
        primitive.SetActive(false);
        cube = primitive.GetComponent<MeshFilter>().sharedMesh;
        Destroy(primitive);
        Shader shader = Shader.Find("Standard");
        if (!shader) return;
        debugMaterial = new Material(shader) { name = "Voxel Debug Overlay", enableInstancing = true };
        debugMaterial.color = new Color(0.32f, 0.88f, 1f, 0.30f);
        debugMaterial.SetColor("_EmissionColor", new Color(0.08f, 0.28f, 0.32f));
        debugMaterial.EnableKeyword("_EMISSION");
        SetTransparent(debugMaterial, BlendMode.OneMinusSrcAlpha);
    }

    private static Color WithAlpha(Color color, float alpha)
    {
        color.a = alpha;
        return color;
    }

    private Material CursorMaterial(BrushToolMode mode) => mode == BrushToolMode.Add ? addCursor : eraseCursor;

    private static Material CreateGlowMaterial()
    {
        Shader shader = Shader.Find("Particles/Standard Unlit");
        if (!shader) shader = Shader.Find("Sprites/Default");
        if (!shader) shader = Shader.Find("Unlit/Color");
        var material = new Material(shader) { name = "Brush Glow" };
        if (material.HasProperty("_SrcBlend")) SetTransparent(material, BlendMode.One);
        return material;
    }

    private static Material CreateTintedMaterial(string label, Color color)
    {
        Material material = CreateGlowMaterial();
        material.name = label;
        material.color = color;
        return material;
    }

    private static void SetTransparent(Material material, BlendMode destination)
    {
        material.SetOverrideTag("RenderType", "Transparent");
        material.SetFloat("_Mode", 2f);
        material.SetInt("_SrcBlend", (int)BlendMode.SrcAlpha);
        material.SetInt("_DstBlend", (int)destination);
        material.SetInt("_ZWrite", 0);
        material.EnableKeyword("_ALPHABLEND_ON");
        material.renderQueue = (int)RenderQueue.Transparent;
    }

    private void OnDisable()
    {
        EndStroke();
        orbiting = false;
        if (cursor) cursor.gameObject.SetActive(false);
    }

    private void OnDestroy()
    {
        ClearStrokes();
        Destroy(glow);
        Destroy(addCursor);
        Destroy(eraseCursor);
        Destroy(debugMaterial);
    }
}
