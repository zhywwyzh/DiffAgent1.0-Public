Shader "DiffExec/CoatedCabinet"
{
    Properties
    {
        _MainTex ("Cabinet atlas", 2D) = "white" {}
        _Color ("Tint", Color) = (1,1,1,1)
        _Mask ("Metal, AO, detail, smoothness", 2D) = "white" {}
        _BumpMap ("Normal", 2D) = "bump" {}
        _Panel ("Local center and half size", Vector) = (0,0,1,1)
        _Cutoff ("Alpha cutoff", Range(0,1)) = 0.5
        _Polish ("Smoothness offset", Float) = 0
    }
    SubShader
    {
        Tags { "RenderType"="TransparentCutout" "Queue"="AlphaTest" }
        CGPROGRAM
        #pragma target 3.5
        #pragma surface surf Standard vertex:vert alphatest:_Cutoff addshadow fullforwardshadows
        #include "UnityStandardUtils.cginc"
        sampler2D _MainTex, _Mask, _BumpMap;
        half4 _Color;
        float4 _Panel;
        half _Polish;
        struct Input { float2 uv_MainTex; float3 localPos; half4 axes; };
        void vert(inout appdata_full v, out Input o)
        {
            UNITY_INITIALIZE_OUTPUT(Input,o);
            o.localPos=v.vertex.xyz;
            o.axes=half4(v.tangent.xy,cross(v.normal,v.tangent.xyz).xy*v.tangent.w);
        }
        void surf(Input IN, inout SurfaceOutputStandard o)
        {
            half4 albedo=tex2D(_MainTex,IN.uv_MainTex)*_Color;
            half4 mask=tex2D(_Mask,IN.uv_MainTex);
            // Handles protrude beyond the plane of the painted steel panel.
            half handle=smoothstep(.010,.016,IN.localPos.z);
            float2 p=IN.localPos.xy-_Panel.xy;
            float2 rim=sign(p)*(1-smoothstep(0,.004,_Panel.zw-abs(p)));
            float2 bevel=rim*(1-handle)*.65;
            half3 normal=UnpackScaleNormal(tex2D(_BumpMap,IN.uv_MainTex),lerp(.28,.85,handle));
            normal.xy+=half2(dot(bevel,IN.axes.xy),dot(bevel,IN.axes.zw));
            o.Normal=normalize(normal);
            o.Albedo=albedo.rgb*lerp(half3(.94,.97,1),half3(1,1,1),handle);
            o.Occlusion=mask.g;
            o.Metallic=lerp(.025,mask.r,handle);
            o.Smoothness=saturate(lerp(.34+.15*mask.a,.71,handle)+_Polish);
            o.Alpha=albedo.a;
        }
        ENDCG
    }
    Fallback "Transparent/Cutout/VertexLit"
}
