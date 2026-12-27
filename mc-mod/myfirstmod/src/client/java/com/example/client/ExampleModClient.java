package com.example.client;

import com.example.client.entity.ModEntityModelLayers;
import com.example.client.entity.PlaneEntityRenderer;
import com.example.client.input.PlaneInputHandler;
import com.example.entity.ModEntities;
import net.fabricmc.api.ClientModInitializer;
import net.minecraft.client.renderer.entity.EntityRenderers;

public class ExampleModClient implements ClientModInitializer {
	@Override
	public void onInitializeClient() {
		// 1. 注册飞机模型层
		ModEntityModelLayers.register();
		// 2. 注册飞机渲染器
		EntityRenderers.register(ModEntities.PLANE, PlaneEntityRenderer::new);
		// 3. 注册客户端输入采集（键鼠 → 网络包）
		PlaneInputHandler.init();
		// 4. 临时诊断：右键时打印准星命中与附近飞机状态
		com.example.client.input.RideDiagnostic.init();
	}
}
