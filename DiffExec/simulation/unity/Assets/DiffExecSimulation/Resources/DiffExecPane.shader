Shader "DiffExec/ClearPane"
{
    Properties { _Color ("Transmission tint", Color) = (.36,.46,.48,.05) }
    SubShader
    {
        Tags { "Queue"="Transparent" "RenderType"="Transparent" "IgnoreProjector"="True" }
        Pass
        {
            ZWrite Off
            Blend One OneMinusSrcAlpha
            CGPROGRAM
            #pragma target 3.0
            #pragma vertex vert
            #pragma fragment frag
            #include "UnityCG.cginc"

            half4 _Color;
            struct Interpolators
            {
                float4 vertex : SV_POSITION;
                float3 position : TEXCOORD0;
                half3 normal : TEXCOORD1;
            };
            Interpolators vert(appdata_base v)
            {
                Interpolators o;
                o.vertex=UnityObjectToClipPos(v.vertex);
                o.position=mul(unity_ObjectToWorld,v.vertex).xyz;
                o.normal=UnityObjectToWorldNormal(v.normal);
                return o;
            }
            half4 frag(Interpolators i) : SV_Target
            {
                float3 view=normalize(_WorldSpaceCameraPos-i.position);
                float3 normal=normalize(i.normal);
                // Thin partitions span multiple rooms. A single box projection
                // stretches bright strips across them, so use direction only.
                float3 dir=reflect(-view,normal);
                half4 encoded=UNITY_SAMPLE_TEXCUBE_LOD(unity_SpecCube0,dir,1.5);
                half3 reflected=DecodeHDR(encoded,unity_SpecCube0_HDR);
                half f=.04+.96*pow(1-saturate(abs(dot(normal,view))),5);
                half tint=(1-f)*_Color.a;
                return half4(reflected*f+_Color.rgb*tint,f+tint);
            }
            ENDCG
        }
    }
    Fallback Off
}
