using System;
using UnityEngine;
using UnityEngine.SceneManagement;

// Keep CityPark.unity byte-identical to v4. Only the park loads this optional prefab.
public sealed class DiffExecParkPeople : MonoBehaviour
{
    public const string Resource="DiffExecParkPeople";
    [Serializable] public class Walker
    {
        public Transform body;
        public Transform[] bones;
        public Vector3 a,b;
        public float speed,offset;
        public Vector3[] bind;
        public float turn;
        public float Period => 2*(Vector3.Distance(a,b)/speed+turn);
        // Constant speed on the straight section, facing the next leg before departure.
        public void Sample(float time)
        {
            float half=Period*.5f,t=Mathf.Repeat(time+offset,Period);
            bool outward=t<half;
            if(!outward)t-=half;
            float walking=half-turn;
            float distance=Mathf.Min(t,walking)*speed;
            float yaw=Mathf.Atan2(b.x-a.x,b.z-a.z)*Mathf.Rad2Deg;
            float blend=Mathf.SmoothStep(0,1,(t-walking)/turn);
            body.localRotation=Quaternion.Euler(0,yaw+(outward?0:180)+180*blend,0);
            body.localPosition=Vector3.Lerp(outward?a:b,outward?b:a,t/walking);
            float drive=Mathf.SmoothStep(0,1,Mathf.Min(t,walking-t)/.19f);
            float phase=distance/(body.localScale.y*1.12f);
            float stride=Mathf.Sin(phase*2*Mathf.PI);
            float rise=-.021f*Mathf.Cos(phase*4*Mathf.PI)*drive;
            Vector3 shift=new Vector3(.018f*stride*drive,-.024f+rise,0);
            Quaternion chest=Quaternion.Euler(3,-7*stride*drive,0);
            Place(0,bind[0]+shift,Quaternion.Euler(0,5*stride*drive,0));
            Place(1,bind[1]+shift,chest);
            Place(2,bones[1].localPosition+chest*(bind[2]-bind[1]),Quaternion.Euler(0,4*Mathf.Sin(time*.82f+offset),0));
            for(int i=0;i<2;i++){
                int j=3+i*6;
                float sign=i==0?1:-1;
                float u=Mathf.Repeat(phase+.5f*i,1);
                float forward=(u<.5f?.28f-1.12f*u:Mathf.SmoothStep(-.28f,.28f,(u-.5f)*2))*drive;
                float lift=u<.5f?0:Mathf.Sin((u-.5f)*2*Mathf.PI)*.12f*drive;
                Vector3 hip=bind[j+3]+shift;
                Vector3 ankle=new Vector3(sign*.098f,bind[j+5].y+lift,bind[j+5].z+forward);
                Vector3 d=ankle-hip;float upper=(bind[j+4]-bind[j+3]).magnitude,lower=(bind[j+5]-bind[j+4]).magnitude;
                float len=Mathf.Min(d.magnitude,upper+lower-.0001f);
                float along=(upper*upper+len*len-lower*lower)/(2*len);
                var knee=hip+d.normalized*along+Vector3.ProjectOnPlane(Vector3.forward,d).normalized*
                    Mathf.Sqrt(Mathf.Max(0,upper*upper-along*along));
                Place(j+3,hip,Quaternion.FromToRotation(bind[j+4]-bind[j+3],knee-hip));
                Place(j+4,knee,Quaternion.FromToRotation(bind[j+5]-bind[j+4],ankle-knee));
                Place(j+5,hip+d.normalized*len,Quaternion.Euler(lift*87,sign*5,0));
                var shoulder=bones[1].localPosition+chest*(bind[j]-bind[1]);
                float swing=forward*65f;
                var arm=Quaternion.Euler(swing+4,0,sign*10)*Vector3.down;
                var elbow=shoulder+arm*(bind[j+1]-bind[j]).magnitude;
                var forearm=Quaternion.Euler(swing-15,0,sign*5)*Vector3.down;
                var hand=elbow+forearm*(bind[j+2]-bind[j+1]).magnitude;
                var wrist=Quaternion.FromToRotation(bind[j+2]-bind[j+1],forearm);
                Place(j,shoulder,Quaternion.FromToRotation(bind[j+1]-bind[j],arm));
                Place(j+1,elbow,wrist);Place(j+2,hand,wrist);
            }
        }
        void Place(int index,Vector3 position,Quaternion rotation)
        {
            bones[index].localPosition=position;bones[index].localRotation=rotation;
        }
    }
    public Walker[] walkers;
    float start;
    void OnEnable(){start=Time.time;}
    void Update(){Sample(Time.time-start);}
    public void Sample(float elapsed)
    {
        foreach(var person in walkers)person.Sample(elapsed);
        Physics.SyncTransforms();
    }
    public static DiffExecParkPeople Spawn()
    {
        var prefab=Resources.Load<GameObject>(Resource);
        if(!prefab)throw new InvalidOperationException("Missing Assets/Resources/DiffExecParkPeople.prefab");
        var instance=Instantiate(prefab);instance.name=Resource;
        SceneManager.MoveGameObjectToScene(instance,SceneManager.GetSceneByName("CityPark"));
        var crowd=instance.GetComponent<DiffExecParkPeople>();crowd.Sample(0);
        return crowd;
    }
    [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.AfterSceneLoad)]
    static void StartPark()
    {
        if(!SceneManager.GetSceneByName("CityPark").isLoaded || FindObjectOfType<DiffExecParkPeople>())return;
        var args=Environment.GetCommandLineArgs();int i=Array.IndexOf(args,"-diffVlnOutput");
        string mode="on";
        if(i>=0&&i+1<args.Length){
            string file=System.IO.Path.Combine(args[i+1],"park-pedestrians.txt");
            if(System.IO.File.Exists(file))mode=System.IO.File.ReadAllText(file).Trim();
        }
        if(mode=="off")return;
        var crowd=Spawn();
        crowd.gameObject.AddComponent<DiffExecTimberLighting>();
        Debug.Log("DIFF_EXEC_PARK_WALKERS "+crowd.walkers.Length);
    }
}
