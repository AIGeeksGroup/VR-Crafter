#if UNITY_EDITOR
using System;
using System.Collections;
using System.Text;
using UnityEditor;
using UnityEngine;
using UnityEngine.Networking;
using UnityEngine.UI;

/// <summary>Preview a structural brief or a local SDXL image before committing it to the saved hole.</summary>
public sealed class PatchDescriptionPanel : MonoBehaviour
{
    [Serializable] private class Brief { public string text; }
    [Serializable] private class Reply { public string status, error, summary, preview_png, normalized; }
    private ModelGenerationServerTest_Voxel generator;
    private RectTransform panel;
    private Font font;
    private Button toggle, mode, preview, apply;
    private InputField input;
    private RawImage picture;
    private Text feedback;
    private Texture2D bitmap;
    private string confirmedText, canonical, png, generation;
    private bool imageMode, pending;
    private int requestNumber;

    public void Initialize(ModelGenerationServerTest_Voxel owner)
    {
        generator=owner;
        font=Font.CreateDynamicFontFromOSFont(new[]{"Microsoft YaHei","Noto Sans CJK SC","Arial"},15);
        toggle=ButtonAt(transform,"Describe edit",262,8,142,32,()=>panel.gameObject.SetActive(!panel.gameObject.activeSelf));
        panel=Rect("Description editor",transform,262,44,252,388);
        panel.gameObject.AddComponent<Image>().color=new Color(.08f,.1f,.13f,.97f);
        mode=ButtonAt(panel,"Structure",8,8,130,30,()=>{
            imageMode=!imageMode; ResetPreview();
            mode.GetComponentInChildren<Text>().text=imageMode?"Image relief":"Structure";
        });
        ButtonAt(panel,"Paste",148,8,94,30,()=>input.text=EditorGUIUtility.systemCopyBuffer);
        var field=Rect("Edit description",panel,8,46,236,66);
        field.gameObject.AddComponent<Image>().color=new Color(.17f,.20f,.23f);
        input=field.gameObject.AddComponent<InputField>();
        input.textComponent=Label(field,"",4,2,228,60);
        input.textComponent.supportRichText=false;
        input.textComponent.alignment=TextAnchor.UpperLeft;
        input.placeholder=Label(field,"Describe the selected surface…",4,2,228,60);
        input.lineType=InputField.LineType.MultiLineNewline;
        input.characterLimit=500;
        input.onValueChanged.AddListener(_=>ResetPreview());
        preview=ButtonAt(panel,"Preview",8,120,110,32,()=>StartCoroutine(Preview()));
        apply=ButtonAt(panel,"Apply preview",127,120,117,32,Apply);
        picture=Rect("Design preview",panel,54,160,144,144).gameObject.AddComponent<RawImage>();
        picture.raycastTarget=false;
        feedback=Label(panel,"",8,311,236,68);
        ResetPreview();
        panel.gameObject.SetActive(false);
    }

    private static RectTransform Rect(string name,Transform parent,int x,int y,int width,int height)
    {
        var r=(RectTransform)new GameObject(name,typeof(RectTransform)).transform;
        r.SetParent(parent,false);
        r.anchorMin=r.anchorMax=r.pivot=new Vector2(0,1);
        r.anchoredPosition=new Vector2(x,-y); r.sizeDelta=new Vector2(width,height);
        return r;
    }

    private Text Label(Transform parent,string value,int x,int y,int w,int h)
    {
        var label=Rect("Label",parent,x,y,w,h).gameObject.AddComponent<Text>();
        label.font=font; label.fontSize=14; label.alignment=TextAnchor.MiddleCenter;
        label.raycastTarget=false; label.text=value;
        return label;
    }

    private Button ButtonAt(Transform parent,string name,int x,int y,int w,int h,UnityEngine.Events.UnityAction click)
    {
        var r=Rect("Desktop "+name,parent,x,y,w,h);
        var bg=r.gameObject.AddComponent<Image>();
        bg.color=new Color(.3f,.43f,.54f);
        var button=r.gameObject.AddComponent<Button>();
        button.targetGraphic=bg; button.onClick.AddListener(click);
        Label(r,name,0,0,w,h);
        return button;
    }

    private void ResetPreview()
    {
        requestNumber++;
        confirmedText=canonical=png=null;
        if(bitmap!=null) Destroy(bitmap);
        bitmap=null;
        if(picture!=null) { picture.texture=null; picture.enabled=false; }
        if(feedback!=null) feedback.text=imageMode ? "Describe an image or material. Preview uses local SDXL." :
            "例如：换成拱形胡桃木窗，配琥珀色玻璃。";
    }

    private IEnumerator Preview()
    {
        ResetPreview();
        int ticket=requestNumber;
        string text=input.text.Trim();
        string url=imageMode?"http://127.0.0.1:8191/preview":generator.DesignUrl;
        pending=true;
        feedback.text="Preparing preview…";
        string firstError=null;
        for(int attempt=0;attempt<(imageMode?1:2);attempt++)
        {
            if(attempt==1)
            {
                url="http://127.0.0.1:8191/interpret";
                feedback.text="Interpreting the description locally…";
            }
            using(var request=new UnityWebRequest(url,"POST"))
            {
                request.uploadHandler=new UploadHandlerRaw(Encoding.UTF8.GetBytes(JsonUtility.ToJson(new Brief{text=text})));
                request.downloadHandler=new DownloadHandlerBuffer();
                request.SetRequestHeader("Content-Type","application/json");
                request.timeout=imageMode?260:90;
                yield return request.SendWebRequest();
                if(ticket!=requestNumber) { pending=false; yield break; }
                if(request.result!=UnityWebRequest.Result.Success)
                {
                    feedback.text=firstError??request.error;
                    break;
                }
                try
                {
                    var reply=JsonUtility.FromJson<Reply>(request.downloadHandler.text);
                    if(reply.status!="done")
                    {
                        feedback.text=firstError??reply.error??"Preview unavailable.";
                        firstError=feedback.text;
                        continue;
                    }
                    bitmap=new Texture2D(2,2);
                    if(!bitmap.LoadImage(Convert.FromBase64String(reply.preview_png))) throw new FormatException("Invalid preview image.");
                    picture.texture=bitmap; picture.enabled=true;
                    confirmedText=text; canonical=string.IsNullOrEmpty(reply.normalized)?text:reply.normalized;
                    png=imageMode?reply.preview_png:""; feedback.text=reply.summary;
                }
                catch(Exception e) { ResetPreview(); feedback.text=e.Message; }
                break;
            }
        }
        pending=false;
    }

    private void LateUpdate()
    {
        if(generator==null || toggle==null) return;
        toggle.interactable=generator.SupportsContourDesign;
        if(generation!=generator.GenerationUrl)
        {
            generation=generator.GenerationUrl; ResetPreview();
        }
        preview.interactable=!pending && generator.SupportsContourDesign && !string.IsNullOrWhiteSpace(input.text);
        mode.interactable=!pending;
        apply.interactable=generator.CanSubmitEdits && generator.HasPendingHole && generator.HoleBounds?.Length==6 &&
            confirmedText!=null && confirmedText==input.text.Trim() && !pending;
    }

    private void Apply()
    {
        if(!apply.interactable) return;
        generator.SubmitRoofPatch("regenerate",generator.HoleCenter,Array.Empty<int>(),generator.HoleBounds,
            generator.HoleDirection,imageMode?"image_relief":"described",description:canonical,previewPng:png);
    }

    private void OnDisable() { requestNumber++; pending=false; }
    private void OnDestroy() { if(bitmap!=null) Destroy(bitmap); if(font!=null) Destroy(font); }
}
#endif
