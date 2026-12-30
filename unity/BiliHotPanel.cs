using UdonSharp;
using UnityEngine;
using UnityEngine.UI;
using VRC.SDKBase;
using VRC.SDK3.Data;
using VRC.SDK3.Image;
using VRC.SDK3.StringLoading;

// Drop this on an UdonBehaviour. Assign the two fixed relay URLs in the Inspector.
// The world never builds a URL at runtime, so runtime VRCUrl restrictions are respected.
[UdonBehaviourSyncMode(BehaviourSyncMode.None)]
public class BiliHotPanel : UdonSharpBehaviour
{
    [Header("Fixed relay URLs from BiliHotGateway")]
    public VRCUrl hotJsonUrl;          // https://your-host/api/hot?limit=12
    public VRCUrl posterSheetUrl;      // https://your-host/hot/sheet.jpg

    [Header("World UI")]
    public Text[] hotTexts;            // 12 text rows, index 0 = rank #1
    public RawImage posterSheet;       // optional: shows the 4x3 poster wall
    public Material posterMaterial;    // optional: material to apply the same texture to

    [Tooltip("VRChat queue limits: keep this above 5 seconds.")]
    public float refreshSeconds = 5.6f;

    private VRCImageDownloader _imageDownloader;
    private IVRCImageDownload _sheetDownload;
    private double _lastUpdated = -1;
    private bool _requestInFlight = false;

    void Start()
    {
        _imageDownloader = new VRCImageDownloader();
        _Refresh();
    }

    void OnDestroy()
    {
        if (_sheetDownload != null)
        {
            _sheetDownload.Dispose();
            _sheetDownload = null;
        }
        if (_imageDownloader != null)
        {
            _imageDownloader.Dispose();
            _imageDownloader = null;
        }
    }

    // Called by Start() and by the delayed timer after each response.
    public void _Refresh()
    {
        if (_requestInFlight)
        {
            return;
        }
        _requestInFlight = true;
        VRCStringDownloader.LoadUrl(hotJsonUrl, this);
    }

    public override void OnStringLoadSuccess(IVRCStringDownload result)
    {
        _requestInFlight = false;
        if (VRCJson.TryDeserializeFromJson(result.Result, out DataToken root))
        {
            if (root.TokenType == TokenType.DataDictionary)
            {
                ApplyState(root.DataDictionary);
            }
        }
        SendCustomEventDelayedSeconds(nameof(_Refresh), Mathf.Max(5.6f, refreshSeconds));
    }

    public override void OnStringLoadError(IVRCStringDownload result)
    {
        _requestInFlight = false;
        Debug.LogWarning("[BiliHotPanel] hot feed error " + result.ErrorCode + ": " + result.Error);
        SendCustomEventDelayedSeconds(nameof(_Refresh), 8f);
    }

    private void ApplyState(DataDictionary root)
    {
        if (!root.TryGetValue("ok", out DataToken okToken) || okToken.TokenType != TokenType.Boolean)
        {
            return;
        }
        if (!okToken.Boolean)
        {
            return;
        }

        double updatedAt = 0;
        if (root.TryGetValue("updated_at", out DataToken updatedToken) && updatedToken.TokenType == TokenType.Double)
        {
            updatedAt = updatedToken.Double;
        }

        if (root.TryGetValue("items", out DataToken itemsToken) && itemsToken.TokenType == TokenType.DataList)
        {
            DataList items = itemsToken.DataList;
            if (hotTexts != null)
            {
                for (int i = 0; i < hotTexts.Length; i++)
                {
                    if (hotTexts[i] == null) continue;
                    if (i >= items.Count)
                    {
                        hotTexts[i].text = "";
                        continue;
                    }
                    if (items[i].TokenType != TokenType.DataDictionary) continue;
                    DataDictionary item = items[i].DataDictionary;
                    string title = GetString(item, "title");
                    string up = GetString(item, "up");
                    string views = FormatCount(GetDouble(item, "views"));
                    hotTexts[i].text = "#" + (i + 1) + "  " + title + "\n" + up + "  ·  " + views;
                }
            }
        }

        // Image loading is limited to one request per five seconds per scene.
        // Only fetch the cover wall when the server actually published a new snapshot.
        if (updatedAt != _lastUpdated && posterSheetUrl != null && _imageDownloader != null)
        {
            _lastUpdated = updatedAt;
            if (_sheetDownload != null)
            {
                _sheetDownload.Dispose();
                _sheetDownload = null;
            }
            TextureInfo info = new TextureInfo();
            info.GenerateMipmaps = false;
            info.FilterMode = FilterMode.Bilinear;
            _sheetDownload = _imageDownloader.DownloadImage(posterSheetUrl, posterMaterial, this, info);
        }
    }

    public override void OnImageLoadSuccess(IVRCImageDownload result)
    {
        if (posterSheet != null && result.Result != null)
        {
            posterSheet.texture = result.Result;
        }
    }

    public override void OnImageLoadError(IVRCImageDownload result)
    {
        Debug.LogWarning("[BiliHotPanel] poster sheet error: " + result.Error);
    }

    private string GetString(DataDictionary dict, string key)
    {
        if (dict.TryGetValue(key, out DataToken token) && token.TokenType == TokenType.String)
        {
            return token.String;
        }
        return "";
    }

    private double GetDouble(DataDictionary dict, string key)
    {
        if (dict.TryGetValue(key, out DataToken token) && token.TokenType == TokenType.Double)
        {
            return token.Double;
        }
        return 0;
    }

    private string FormatCount(double value)
    {
        if (value >= 100000000)
        {
            return (value / 100000000.0).ToString("0.0") + "亿播放";
        }
        if (value >= 10000)
        {
            return (value / 10000.0).ToString("0.0") + "万播放";
        }
        return ((int)value) + "播放";
    }
}
