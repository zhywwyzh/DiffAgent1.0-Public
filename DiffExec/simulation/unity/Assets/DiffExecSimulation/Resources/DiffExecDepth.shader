Shader "Hidden/DiffExecDepth" {
    SubShader { Pass {
        ZWrite On ZTest LEqual Cull Back
        CGPROGRAM
        #pragma vertex vert
        #pragma fragment frag
        #include "UnityCG.cginc"
        struct Output { float4 pos : SV_POSITION; float z : TEXCOORD0; };
        Output vert(float4 vertex : POSITION) {
            Output o;
            o.pos = UnityObjectToClipPos(vertex);
            o.z = -UnityObjectToViewPos(vertex).z;
            return o;
        }
        float frag(Output i) : SV_Target { return i.z; }
        ENDCG
    } }
}
