using UnityEngine;

/// <summary>Moves the controls panel along a controller ray in world space.</summary>
public sealed class QuestPanelHandle : MonoBehaviour
{
    private Transform hand;
    private Transform eye;
    private Vector3 localGrabPoint;
    private float distance;

    public bool IsHeld => hand != null;
    public bool WasMoved { get; private set; }

    public void SetWearer(Transform centerEye) => eye = centerEye;

    public void FaceWearer()
    {
        if (eye == null) return;
        Transform panel = transform.parent;
        // Canvas text faces local -Z. World up keeps text level as the wearer tilts their head.
        Vector3 forward = panel.position - eye.position;
        if (forward.sqrMagnitude < 0.0025f) return;
        forward.Normalize();
        Vector3 right = Vector3.Cross(Vector3.up, forward);
        if (right.sqrMagnitude < 0.0001f)
            right = Vector3.ProjectOnPlane(panel.right, forward);
        panel.rotation = Quaternion.LookRotation(forward, Vector3.Cross(forward, right));
    }

    private MeshRenderer bar;

    private void Awake()
    {
        // A solid horizontal capsule stays visible from both sides of the floating panel.
        var capsule = GameObject.CreatePrimitive(PrimitiveType.Capsule);
        capsule.name = "Visible grab bar";
        capsule.GetComponent<Collider>().enabled = false;
        capsule.transform.SetParent(transform, false);
        capsule.transform.localRotation = Quaternion.Euler(0f, 0f, 90f);
        capsule.transform.localScale = new Vector3(16f, 90f, 16f);
        bar = capsule.GetComponent<MeshRenderer>();
        bar.sharedMaterial = new Material(Shader.Find("Sprites/Default"));
    }

    private void OnDestroy()
    {
        if (bar != null) Destroy(bar.sharedMaterial);
    }

    public bool TryGrab(Transform pointer, float hitDistance)
    {
        if (IsHeld) return false;
        hand = pointer;
        bar.sharedMaterial.color = Color.cyan;
        distance = hitDistance;
        localGrabPoint = transform.parent.InverseTransformPoint(pointer.position + pointer.forward * distance);
        WasMoved = true;
        return true;
    }

    public Vector3 Move(float stick, float maxDistance)
    {
        if (Mathf.Abs(stick) > 0.2f)
        {
            float speed = Mathf.Sign(stick) * (Mathf.Abs(stick) - 0.2f) * 1.5f;
            distance = Mathf.Clamp(distance + speed * Time.unscaledDeltaTime, 0.25f, maxDistance);
        }
        Vector3 point = hand.position + hand.forward * distance;
        Transform panel = transform.parent;
        panel.position += point - panel.TransformPoint(localGrabPoint);
        FaceWearer();
        panel.position += point - panel.TransformPoint(localGrabPoint);
        return point;
    }

    public void Release()
    {
        hand = null;
        bar.sharedMaterial.color = Color.white;
    }
    public void ResetPlacement() => WasMoved = false;
}
