package com.ro.probe;

import android.app.Activity;
import android.os.Bundle;
import com.ro.core.RoActionBuffer;
import com.ro.core.RoCore;
import com.ro.core.RoPlan;
import com.ro.core.RoSdkEntry;
import com.ro.core.RoState;
import com.ro.core.host.PlanLoader;
import com.ro.core.host.RoUnityTelemetry;
import java.util.Collections;

/**
 * 探针：**真的调一次** Core —— 让 R8 保留「可达的那部分 class」。
 *
 * <p>一个什么都不调的空壳 App 里，R8 会把整个 AAR 裁掉，
 * 于是「产物能不能被消费」这件事根本测不出来（连 dex 都不会生成）。
 *
 * <p>调的类**正是 Unity Android 桥接真正用到的那一组**
 * （见 {@code core/bindings/unity/Plugins/Android/RoUnityBridge.java} 的 import 列表）。
 */
public class ProbeActivity extends Activity {
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        RoSdkEntry entry = new RoSdkEntry(0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 1);
        RoPlan plan = new RoPlan(new RoSdkEntry[] { entry }, 1, 0, 0, 1, 0);
        RoState state = new RoState(0, 0, 0L, 0L, 0, 0);
        RoActionBuffer buffer = new RoActionBuffer(32);
        RoCore.INSTANCE.onEventInto(plan, 0, 0L, state, buffer);

        // PlanLoader：magic 对、版本不对 → 走 Rejected 分支（不抛）。
        byte[] planBytes = new byte[128];
        byte[] magic = "ROPL".getBytes();
        System.arraycopy(magic, 0, planBytes, 0, 4);
        PlanLoader.INSTANCE.load(planBytes);

        RoUnityTelemetry.INSTANCE.install(
                "https://example.invalid/ro", "unity", "1.0.0",
                Boolean.FALSE, null, Collections.<Integer, String>emptyMap(), null);
        RoUnityTelemetry.INSTANCE.sessionStart();
        RoUnityTelemetry.INSTANCE.uninstall();
    }
}
