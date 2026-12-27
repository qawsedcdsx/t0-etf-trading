package com.example.network;

import com.example.ExampleMod;
import net.minecraft.network.RegistryFriendlyByteBuf;
import net.minecraft.network.codec.ByteBufCodecs;
import net.minecraft.network.codec.StreamCodec;
import net.minecraft.network.protocol.common.custom.CustomPacketPayload;

/**
 * 客户端 → 服务器 的飞机操控输入包。
 *
 * 1.21 网络 API：自定义包实现 CustomPacketPayload，
 * 提供 Type 和 StreamCodec，用 PayloadTypeRegistry 注册。
 */
public record PlaneInputC2SPayload(float throttle, float pitch, float roll) implements CustomPacketPayload {

    public static final CustomPacketPayload.Type<PlaneInputC2SPayload> TYPE =
            new CustomPacketPayload.Type<>(ExampleMod.id("plane_input"));

    public static final StreamCodec<RegistryFriendlyByteBuf, PlaneInputC2SPayload> CODEC = StreamCodec.composite(
            ByteBufCodecs.FLOAT, PlaneInputC2SPayload::throttle,
            ByteBufCodecs.FLOAT, PlaneInputC2SPayload::pitch,
            ByteBufCodecs.FLOAT, PlaneInputC2SPayload::roll,
            PlaneInputC2SPayload::new
    );

    @Override
    public CustomPacketPayload.Type<? extends CustomPacketPayload> type() {
        return TYPE;
    }
}
