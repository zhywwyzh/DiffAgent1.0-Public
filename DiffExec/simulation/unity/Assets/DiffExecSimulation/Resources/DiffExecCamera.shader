Shader "Hidden/DiffExecCamera"
{
    Properties { _MainTex ("Frame", 2D) = "white" {} }
    SubShader
    {
        Cull Off ZWrite Off ZTest Always
        Pass
        {
            CGPROGRAM
            #pragma vertex vert_img
            #pragma fragment frag
            #pragma multi_compile_local __ LOCAL_CONTACTS
            #pragma target 3.0
            #include "UnityCG.cginc"
            sampler2D _MainTex;
            float4 _MainTex_TexelSize, _CameraResponse, _Lens;
            float3 _Turn, _Travel;
            UNITY_DECLARE_DEPTH_TEXTURE(_CameraDepthTexture);
            float depthAt(float2 uv)
            {
                return LinearEyeDepth(SAMPLE_DEPTH_TEXTURE(_CameraDepthTexture,uv));
            }
            float contact(float2 uv, float2 delta, float depth)
            {
                float diff=depth-depthAt(uv+delta);
                return smoothstep(.008,.045,diff)*(1-smoothstep(.055,.24,diff));
            }
            float3 eyePoint(float2 uv)
            {
                return float3((uv-_Lens.zw)/_Lens.xy,1)*depthAt(uv);
            }
            float3 tangentAt(float2 uv,float2 stepUV,float3 p)
            {
                float3 a=eyePoint(uv+stepUV)-p;
                float3 b=p-eyePoint(uv-stepUV);
                return abs(a.z)<abs(b.z) ? a : b;
            }
            // Reconstruct a surface normal from the nearer side of each depth
            // discontinuity. Flat and sloping surfaces should not shade themselves.
            float visibility(float2 uv,float depth)
            {
                if (depth>14) return 1;
                float3 p=float3((uv-_Lens.zw)/_Lens.xy,1)*depth;
                float2 texel=abs(_MainTex_TexelSize.xy);
                float3 n=cross(tangentAt(uv,float2(0,texel.y),p),
                               tangentAt(uv,float2(texel.x,0),p));
                n*=rsqrt(max(1e-24,dot(n,n)));
                float2 radius=_Lens.xy*min(.13,.17/depth);
                float angle=6.283185*frac(52.982*frac(dot(floor(uv/texel),float2(.06711056,.00583715))));
                float2 dir=float2(cos(angle),sin(angle));
                float sum=0;
                [unroll] for(int i=0;i<16;i++)
                {
                    float2 q=uv+dir*radius*((i+.75)/16);
                    float3 v=eyePoint(q)-p;
                    float d2=max(1e-8,dot(v,v));
                    float cosine=saturate((dot(n,v)-.001)*rsqrt(d2)-.06);
                    float valid=all(q==saturate(q)) ? 1 : 0;
                    sum+=valid*cosine*saturate(1-d2/(.19*.19));
                    dir=mul(float2x2(-.737369,-.675490,.675490,-.737369),dir);
                }
                return 1-min(.34,.98*sum/16)*saturate((14-depth)*.25);
            }
            float4 frag(v2f_img input) : SV_Target
            {
                float2 uv=input.uv;
                float depth=max(.1,depthAt(uv));
                #ifdef LOCAL_CONTACTS
                float shade=visibility(uv,depth);
                #else
                float2 stepUV = clamp(.025/depth,.0015,.009)*_Lens.xy;
                float occlusion=contact(uv,float2(stepUV.x,0),depth)+contact(uv,float2(-stepUV.x,0),depth)
                    +contact(uv,float2(0,stepUV.y),depth)+contact(uv,float2(0,-stepUV.y),depth);
                float shade=1-.065*occlusion;
                #endif
                // First-order pinhole optical flow for a static scene over the shutter interval.
                float3 ray=float3((uv-_Lens.zw)/_Lens.xy,1);
                float3 change=_Travel/depth+cross(_Turn,ray);
                float2 blur=clamp((change.xy-ray.xy*change.z)*_Lens.xy,-.009,.009);
                float3 rgb=tex2D(_MainTex,uv).rgb*.5
                    +.25*(tex2D(_MainTex,uv-blur*.35).rgb+tex2D(_MainTex,uv+blur*.35).rgb);
                rgb *= shade*float3(1+_CameraResponse.y,1,1-_CameraResponse.y);
                float gain=_CameraResponse.x;
                rgb=max(0,rgb)*gain/max(.2,1+(gain-1)*saturate(rgb));
                #ifdef LOCAL_CONTACTS
                // Soft highlight shoulder before the RGB8 resolve. Scale all
                // channels equally to retain the color of bright reflections.
                float peak=max(rgb.r,max(rgb.g,rgb.b));
                float excess=max(0,peak-.78);
                float mapped=min(peak,.78)+.22*(1-exp(-excess/.22));
                rgb*=mapped/max(1e-6,peak);
                #endif
                float2 pixel=floor(uv*_MainTex_TexelSize.zw);
                float rnd=frac(52.982*frac(dot(pixel,float2(.06711056,.00583715))+.137*_CameraResponse.w));
                rgb+=(rnd-.5)*_CameraResponse.z*3;
                return float4(saturate(rgb),1);
            }
            ENDCG
        }
        // Run once per shared car mask. Retain the original AO and smoothness.
        Pass
        {
            CGPROGRAM
            #pragma vertex vert_img
            #pragma fragment carMask
            #include "UnityCG.cginc"
            sampler2D _MainTex;
            float4 carMask(v2f_img input) : SV_Target
            {
                float4 mask=tex2D(_MainTex,input.uv);
                mask.r *= 1-smoothstep(.8,.97,mask.r)*smoothstep(.86,.95,mask.a);
                return mask;
            }
            ENDCG
        }
    }
}
