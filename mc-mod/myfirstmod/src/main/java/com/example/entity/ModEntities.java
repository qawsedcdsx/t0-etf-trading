package com.example.entity;

import com.example.ExampleMod;
import net.minecraft.core.Registry;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.core.registries.Registries;
import net.minecraft.resources.ResourceKey;
import net.minecraft.world.entity.EntityType;
import net.minecraft.world.entity.MobCategory;
import net.minecraft.world.item.Item;

/**
 * 注册所有自定义实体和生成物品。
 */
public class ModEntities {

    // 飞机实体：碰撞箱 3.5 宽 x 1.6 高（比可视模型略大，更容易右键点中），客户端跟踪范围 10 格
    public static final EntityType<PlaneEntity> PLANE = Registry.register(
            BuiltInRegistries.ENTITY_TYPE,
            ExampleMod.id("plane"),
            EntityType.Builder.<PlaneEntity>of(PlaneEntity::new, MobCategory.MISC)
                    .sized(3.5F, 1.6F)
                    .clientTrackingRange(10)
                    .build(ResourceKey.create(Registries.ENTITY_TYPE, ExampleMod.id("plane")))
    );

    // 飞机生成杖（右键地面生成一架飞机）
    // 1.21 要求构造物品前先在 Properties 上设置 id
    public static final Item PLANE_SPAWNER = Registry.register(
            BuiltInRegistries.ITEM,
            ExampleMod.id("plane_spawner"),
            new PlaneItem(new Item.Properties().setId(
                    ResourceKey.create(Registries.ITEM, ExampleMod.id("plane_spawner"))))
    );

    public static void initialize() {
        ExampleMod.LOGGER.info("已注册飞机实体: {}", PLANE);
    }
}
