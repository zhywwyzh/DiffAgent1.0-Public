Shader "DiffExec/TwoSidedFoliage"
{
    Properties
    {
        _MainTex ("Color", 2D) = "white" {}
        _Mask ("Leaf mask", 2D) = "white" {}
        _Cutoff ("Cutoff", Range(0,1)) = 0.43
    }
    SubShader
    {
        Tags {"Queue"="AlphaTest" "RenderType"="TransparentCutout"}
        Cull Off
        CGPROGRAM
        #pragma target 3.0
        #pragma surface surf Standard alphatest:_Cutoff addshadow fullforwardshadows
        sampler2D _MainTex, _Mask;
        struct Input { float2 uv_MainTex; float facing : VFACE; };
        void surf(Input IN, inout SurfaceOutputStandard o)
        {
            half3 leaf=tex2D(_MainTex,IN.uv_MainTex).rgb;
            o.Albedo=leaf*half3(.84,1.18,.74);
            o.Normal=half3(0,0,IN.facing>0 ? 1 : -1);
            o.Smoothness=.23;
            o.Alpha=tex2D(_Mask,IN.uv_MainTex).r;
        }
        ENDCG
    }
    Fallback "Transparent/Cutout/VertexLit"
}
