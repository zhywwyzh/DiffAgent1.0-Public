Shader "DiffExec/MeasuredSurface"
{
    Properties
    {
        _Color ("Tint", Color) = (1,1,1,1)
        _MainTex ("Original atlas", 2D) = "white" {}
        _BumpMap ("Base normal", 2D) = "bump" {}
        _BumpScale ("Base normal strength", Float) = 1
        _OcclusionMap ("Base occlusion", 2D) = "white" {}
        _Scan ("Diffuse", 2D) = "grey" {}
        _ScanNormal ("OpenGL normal", 2D) = "bump" {}
        _ARM ("Occlusion Roughness Metalness", 2D) = "white" {}
        _Surface ("UV scale, diffuse weight, normal weight, mean brightness", Vector) = (1,1,1,1)
        _Finish ("Smoothness bias, sky fill", Vector) = (0,0,0,0)
    }
    SubShader
    {
        Tags { "RenderType"="Opaque" }
        CGPROGRAM
        #pragma surface surf Measured fullforwardshadows addshadow exclude_path:deferred
        #pragma target 3.0
        #pragma multi_compile_local __ TIRE_CONTACTS
        #include "UnityPBSLighting.cginc"
        #include "UnityStandardUtils.cginc"
        sampler2D _MainTex, _BumpMap, _OcclusionMap, _Scan, _ScanNormal, _ARM;
        half4 _Color, _Surface, _Finish;
        half _BumpScale;
        float4 _Irradiance[6];
        int _Vehicles;
        float4x4 _Footprints[8];

        inline half4 LightingMeasured(SurfaceOutputStandard s, half3 v, UnityGI gi)
        {
            return LightingStandard(s, v, gi);
        }
        inline void LightingMeasured_GI(SurfaceOutputStandard s, UnityGIInput data, inout UnityGI gi)
        {
            LightingStandard_GI(s, data, gi);
            // Ambient cube indexed by world normal. The original lightmaps and
            // reflection probes still provide the local lighting and specular.
            half3 n = normalize(s.Normal);
            half3 w = n*n;
            half3 incoming = w.x*(n.x>0 ? _Irradiance[0].rgb : _Irradiance[1].rgb)
                           + w.y*(n.y>0 ? _Irradiance[2].rgb : _Irradiance[3].rgb)
                           + w.z*(n.z>0 ? _Irradiance[4].rgb : _Irradiance[5].rgb);
            gi.indirect.diffuse += incoming * (_Finish.y*s.Occlusion);
        }
        struct Input { float2 uv_MainTex; float2 uv_Scan; float3 worldPos; };
        void surf(Input IN, inout SurfaceOutputStandard o)
        {
            float2 uv = IN.uv_Scan*_Surface.x;
            half3 base = tex2D(_MainTex,IN.uv_MainTex).rgb*_Color.rgb;
            half3 scan = tex2D(_Scan,uv).rgb;
            half3 arm = tex2D(_ARM,uv).rgb;
            half luma = dot(scan,half3(.2126,.7152,.0722));
            // Keep the authored colors and labels. Scanned relief remains
            // registered to the mesh, independent of camera or frame number.
            half3 detail = lerp(luma.xxx,scan,_Finish.z)/_Surface.w;
            o.Albedo = saturate(base*lerp(1,clamp(detail,.35,2),_Surface.y));
            half3 normal = tex2D(_ScanNormal,uv).xyz*2-1;
            normal.xy *= _Surface.z;
            o.Normal = BlendNormals(UnpackScaleNormal(tex2D(_BumpMap,IN.uv_MainTex),_BumpScale),normalize(normal));
            o.Occlusion = tex2D(_OcclusionMap,IN.uv_MainTex).g * lerp(1,arm.r,.45);
            for (int i=0; i<_Vehicles; ++i)
            {
                float3 local = mul(_Footprints[i],float4(IN.worldPos,1)).xyz;
                float3 p = abs(local);
                float edge = max(max(p.x,p.z), abs(p.y)*4);
                o.Occlusion *= .35+.65*smoothstep(.68,1.24,edge);
                #ifdef TIRE_CONTACTS
                // Convert the normalized footprint back to metres. A soft
                // contact patch extends slightly beyond the rubber on asphalt.
                float2 wheel=float2(p.x*1.020-.78,abs(local.z*2.206+.0345)-1.3205);
                float2 delta=wheel/float2(.158,.196);
                float tire=(1-smoothstep(.25,1.55,length(delta)))*(1-smoothstep(.025,.12,p.y));
                o.Occlusion*=1-.85*tire;
                o.Albedo*=1-.42*tire;
                #endif
            }
            o.Smoothness = saturate(1-arm.g+_Finish.x);
            o.Metallic = arm.b;
            o.Alpha = 1;
        }
        ENDCG
    }
    FallBack "Diffuse"
}
