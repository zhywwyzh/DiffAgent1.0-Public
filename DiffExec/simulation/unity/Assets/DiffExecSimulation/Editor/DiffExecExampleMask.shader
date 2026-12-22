Shader "Hidden/DiffExecExampleMask" {
    Properties { _ExampleTargetColor ("Target color", Color) = (0,0,0,1) }
    SubShader {
        Tags { "RenderType"="Opaque" }
        Pass {
            ZWrite On ZTest LEqual Cull Back
            CGPROGRAM
            #pragma vertex vert
            #pragma fragment frag
            #include "UnityCG.cginc"
            struct appdata { float4 vertex : POSITION; };
            struct v2f { float4 pos : SV_POSITION; };
            fixed4 _ExampleTargetColor;
            v2f vert(appdata v) { v2f o; o.pos=UnityObjectToClipPos(v.vertex); return o; }
            fixed4 frag(v2f i) : SV_Target { return _ExampleTargetColor; }
            ENDCG
        }
    }
}
