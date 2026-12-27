package com.example.entity;

import net.minecraft.core.BlockPos;
import net.minecraft.core.Direction;
import net.minecraft.world.InteractionResult;
import net.minecraft.world.item.Item;
import net.minecraft.world.item.context.UseOnContext;
import net.minecraft.world.level.Level;

/**
 * 飞机生成杖：右键地面时在点击位置上方生成一架飞机。
 * 骑乘走 PlaneEntity.interactAt（飞机继承 Entity，不是 LivingEntity，
 * 所以物品的 interactLivingEntity 对它无效）。
 */
public class PlaneItem extends Item {

    public PlaneItem(Properties properties) {
        super(properties);
    }

    @Override
    public InteractionResult useOn(UseOnContext context) {
        Level level = context.getLevel();
        com.example.ExampleMod.LOGGER.info("[飞机杖] useOn 被调用! 服务器端={} 手={}", !level.isClientSide(), context.getHand());
        if (!level.isClientSide()) {
            Direction face = context.getClickedFace();
            BlockPos pos = context.getClickedPos().relative(face);
            PlaneEntity plane = new PlaneEntity(ModEntities.PLANE, level);
            plane.setPos(pos.getX() + 0.5, pos.getY() + 0.5, pos.getZ() + 0.5);
            level.addFreshEntity(plane);
            com.example.ExampleMod.LOGGER.info("[飞机杖] 已生成飞机 at {}", pos);
        }
        return InteractionResult.SUCCESS;
    }
}
