package com.example.network;

import com.example.entity.PlaneEntity;
import net.fabricmc.fabric.api.networking.v1.PayloadTypeRegistry;
import net.fabricmc.fabric.api.networking.v1.ServerPlayNetworking;
import net.minecraft.server.level.ServerPlayer;

/**
 * 集中注册所有网络包（服务器端）。
 * 在 common initializer 的 onInitialize 中调用。
 */
public class ModNetworking {

    public static void register() {
        // 1. 注册 C2S（客户端→服务器）包类型
        PayloadTypeRegistry.playC2S().register(PlaneInputC2SPayload.TYPE, PlaneInputC2SPayload.CODEC);

        // 2. 服务器接收输入包：在主线程里更新飞机的操控状态
        ServerPlayNetworking.registerGlobalReceiver(PlaneInputC2SPayload.TYPE, (payload, context) -> {
            context.server().execute(() -> {
                ServerPlayer player = context.player();
                if (player.getVehicle() instanceof PlaneEntity plane) {
                    plane.setControlInput(payload.throttle(), payload.pitch(), payload.roll());
                }
            });
        });
    }
}
