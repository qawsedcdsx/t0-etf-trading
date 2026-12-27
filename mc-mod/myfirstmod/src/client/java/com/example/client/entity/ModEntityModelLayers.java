package com.example.client.entity;

import com.example.ExampleMod;
import net.fabricmc.fabric.api.client.rendering.v1.EntityModelLayerRegistry;
import net.minecraft.client.model.geom.ModelLayerLocation;

/**
 * 注册飞机的模型层。模型层定义了模型的几何形状（LayerDefinition），
 * 渲染时通过 bakeLayer 取出并实例化。
 */
public class ModEntityModelLayers {

    public static final ModelLayerLocation PLANE =
            new ModelLayerLocation(ExampleMod.id("plane"), "main");

    public static void register() {
        EntityModelLayerRegistry.registerModelLayer(PLANE, PlaneEntityModel::createBodyLayer);
    }
}
